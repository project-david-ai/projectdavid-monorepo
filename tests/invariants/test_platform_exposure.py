"""What the repository ships lets no caller on the network use a data store or a compute
interface that asks for no credential (INV-ARC-05), and no container takes more of the host or
more settings than its service uses (INV-ARC-07).

Every compose file and generator is found by ``every_compose_document``, so that one added later
is checked too.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import re
import sys
import types
from types import SimpleNamespace

import pytest
from invariant_support import COMPOSE_SOURCES, every_compose_document

#: A data store of the stack, by the name that a compose file gives it or by its image.
STORE_NAMES = {"db": "mysql", "redis": "redis", "qdrant": "qdrant", "samba": "samba"}
STORE_IMAGES = {
    "mysql": "mysql",
    "mariadb": "mysql",
    "redis": "redis",
    "valkey": "redis",
    "qdrant": "qdrant",
    "samba": "samba",
}
#: A value that the deployment has to provide: no default, and compose stops without it.
REQUIRED = r"\$\{%s:\?[^}]+\}"
#: A credential with a value of the repository's own to fall back on.
FALLBACK = re.compile(r"\$\{\w*(?:PASSWORD|SECRET|TOKEN|KEY)\w*:?-[^}]+\}")
CREDENTIALS = (
    "MYSQL_ROOT_PASSWORD",
    "MYSQL_PASSWORD",
    "REDIS_PASSWORD",
    "QDRANT_API_KEY",
    "SMBCLIENT_PASSWORD",
)
LOOPBACK = ("127.0.0.1", "[::1]")
#: The services that ask every caller for a credential, by the names compose files give them
#: (nginx passes a request only to such a one). Every other service is published on this host.
AUTHENTICATING = frozenset({"api", "router", "training-api", "nginx"})
#: What the proxy may pass a request to, by the address it names.
PROXY_UPSTREAMS = frozenset({"api", "training_api"})
#: The planes that set up their own firewall, the only services that are given capabilities.
NETWORK_PLANES = frozenset({"coding-egress", "coding-git", "agent-egress"})
#: The services that the operator's ``.env`` belongs to as a whole.
WHOLE_ENV_FILE = frozenset({"api"})
TRAINING = "apps/core/src/api/training"
#: What each training or inference service runs: its Python entry points, and its shell ones.
ENTRY_POINTS = {
    "training-api": ((f"{TRAINING}/app.py",), ()),
    "training-worker": ((f"{TRAINING}/worker.py", f"{TRAINING}/unsloth_train.py"), ()),
    "inference-worker": (
        (f"{TRAINING}/inference_worker.py",),
        ("apps/core/docker/inference/entrypoint.sh",),
    ),
}
#: Settings that a library or the GPU runtime reads, without the service naming them.
LIBRARY_SETTINGS = frozenset(
    {
        "PYTHONUNBUFFERED",
        "NVIDIA_VISIBLE_DEVICES",
        "NVIDIA_DRIVER_CAPABILITIES",
        "HF_TOKEN",
        "HF_HOME",
        "HF_HUB_OFFLINE",
        "RAY_IGNORE_VERSION_MISMATCH",
        "VLLM_USE_V2_MODEL_RUNNER",
    }
)


def every_document(code_root):
    documents = every_compose_document(code_root)
    shipped = {name for name in COMPOSE_SOURCES if (code_root / name).is_file()}
    assert shipped and shipped <= set(documents), "the search misses a shipped stack"
    return documents


def every_service(code_root):
    for relative, document in every_document(code_root).items():
        for name, service in (document.get("services") or {}).items():
            yield relative, name, service or {}


def environment(service) -> dict[str, str]:
    values = service.get("environment") or {}
    if isinstance(values, dict):
        return {key: str(value) for key, value in values.items()}
    return dict(str(item).partition("=")[::2] for item in values)


def mapping_parts(text: str) -> list[str]:
    """A short-syntax port split at its colons, those of ``${..}`` and ``[..]`` aside."""
    parts, current, depth = [], "", 0
    for character in text:
        depth += {"{": 1, "[": 1, "}": -1, "]": -1}.get(character, 0)
        if character == ":" and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += character
    return [*parts, current]


def on_loopback(port) -> bool:
    """Whether a published port is reachable from this host alone, unless the operator says
    otherwise (``${NAME:-127.0.0.1}``)."""
    if isinstance(port, dict):
        address = str(port.get("host_ip", ""))
    else:
        parts = mapping_parts(str(port))
        address = parts[0] if len(parts) == 3 else ""
    named = re.fullmatch(r"\$\{\w+:-([^}]*)\}", address)
    return (named.group(1) if named else address) in LOOPBACK


def store_kind(name: str, service) -> str | None:
    image = str(service.get("image", "")).split("@")[0].rsplit("/", 1)[-1]
    return STORE_IMAGES.get(image.split(":")[0], STORE_NAMES.get(name))


@pytest.mark.parametrize(
    ("port", "expected"),
    [
        ("6379:6379", False),
        ("6379", False),
        ("0.0.0.0:6379:6379", False),
        ("10.0.0.5:6379:6379", False),
        ("127.0.0.1:6379:6379", True),
        ("[::1]:6379:6379", True),
        ("${BIND:-127.0.0.1}:8265:8265", True),
        ("${BIND:-0.0.0.0}:8265:8265", False),
        ("${BIND}:8265:8265", False),
        ({"target": 6379, "published": "6379"}, False),
        ({"target": 6379, "published": "6379", "host_ip": "127.0.0.1"}, True),
    ],
)
@pytest.mark.invariant("INV-ARC-05")
def test_the_check_tells_a_loopback_publication_from_any_other(port, expected):
    assert on_loopback(port) is expected


@pytest.mark.invariant("INV-ARC-05")
def test_no_shipped_compose_file_publishes_a_data_store_beyond_this_host(code_root):
    found = []
    for relative, name, service in every_service(code_root):
        if store_kind(name, service) is None:
            continue
        if service.get("network_mode") == "host":
            found.append(f"{relative}: {name} is on the host's network")
        found += [
            f"{relative}: {name} publishes {port}"
            for port in service.get("ports") or []
            if not on_loopback(port)
        ]
    assert not found, "\n".join(found)


@pytest.mark.invariant("INV-ARC-05")
def test_every_shipped_data_store_asks_for_a_credential_of_the_deployment(code_root):
    checked = set()
    for relative, name, service in every_service(code_root):
        kind = store_kind(name, service)
        # a definition without an image adds to one that has it
        if kind is None or "image" not in service:
            continue
        where = f"{relative}: {name}"
        settings = environment(service)
        if kind == "mysql":
            for variable in ("MYSQL_ROOT_PASSWORD", "MYSQL_PASSWORD"):
                assert re.fullmatch(
                    REQUIRED % variable, settings.get(variable, "")
                ), where
        elif kind == "redis":
            command = service.get("command") or []
            assert isinstance(command, list) and "--requirepass" in command, where
            value = command[command.index("--requirepass") + 1]
            assert re.fullmatch(REQUIRED % "REDIS_PASSWORD", value), where
        elif kind == "qdrant":
            key = settings.get("QDRANT__SERVICE__API_KEY", "")
            assert re.fullmatch(REQUIRED % "QDRANT_API_KEY", key), where
        else:
            user = settings.get("USER", "")
            password = REQUIRED % "SMBCLIENT_PASSWORD"
            assert re.fullmatch(r"[^;]+;" + password, user), where
        checked.add(kind)
    assert checked >= {"mysql", "redis", "samba"}, checked


@pytest.mark.invariant("INV-ARC-05")
def test_no_shipped_compose_file_holds_a_password_to_fall_back_on(code_root):
    def strings(value):
        if isinstance(value, dict):
            for item in value.values():
                yield from strings(item)
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)
        elif isinstance(value, str):
            yield value

    found = [
        f"{relative}: {match.group(0)}"
        for relative, document in every_document(code_root).items()
        for text in strings(document)
        for match in FALLBACK.finditer(text)
    ]
    assert not found, "\n".join(found)


@pytest.mark.invariant("INV-ARC-05")
def test_every_shipped_client_of_a_data_store_presents_its_credential(code_root):
    clients = 0
    for relative, name, service in every_service(code_root):
        where = f"{relative}: {name}"
        settings = environment(service)
        if "REDIS_URL" in settings:
            address = r"redis://:\$\{REDIS_PASSWORD\}@redis:6379/\d+"
            assert re.fullmatch(address, settings["REDIS_URL"]), where
            clients += 1
        if settings.get("QDRANT_URL") == "http://qdrant:6333":
            key = settings.get("QDRANT_API_KEY", "")
            assert re.fullmatch(REQUIRED % "QDRANT_API_KEY", key), where
            clients += 1
    assert clients, "no client of a data store was found"


@pytest.mark.invariant("INV-ARC-05")
def test_both_setup_tools_make_each_credential_for_the_deployment():
    from projectdavid_platform.start_orchestration import Orchestrator
    from src.api.entities_api.cli.docker_manager import DockerManager

    for tool in (Orchestrator, DockerManager):
        assert set(CREDENTIALS) <= set(tool._GENERATED_SECRETS), tool.__name__
    made = {
        DockerManager._GENERATED_ENV_VALUES["REDIS_PASSWORD"]() for _ in range(2)
    } | {DockerManager._GENERATED_ENV_VALUES["QDRANT_API_KEY"]() for _ in range(2)}
    assert len(made) == 4 and all(len(value) >= 32 for value in made)


@pytest.mark.invariant("INV-ARC-05")
def test_no_shipped_compose_file_publishes_a_compute_interface_beyond_this_host(
    code_root,
):
    found, checked = [], set()
    for relative, name, service in every_service(code_root):
        if name in AUTHENTICATING:
            continue
        where = f"{relative}: {name}"
        if service.get("network_mode") == "host":
            found.append(f"{where} is on the host's network")
        found += [
            f"{where} publishes {port}"
            for port in service.get("ports") or []
            if not on_loopback(port)
        ]
        if service.get("ports"):
            checked.add(name)
    assert not found, "\n".join(found)
    assert {"inference-worker", "jaeger"} <= checked, checked


def proxy_upstreams(text: str) -> set[str]:
    """Every host that an nginx configuration names as a destination, commented lines too:
    a block that an operator uncomments must not pass a request to anything else."""
    lines = "\n".join(line.lstrip().lstrip("#") for line in text.splitlines())
    hosts, used = set(), set()
    for target in re.findall(r"\b(?:proxy|grpc|fastcgi|uwsgi)_pass\s+([^\s;]+)", lines):
        host = re.split(r"[:/]", re.sub(r"^\w+://", "", target), maxsplit=1)[0]
        (used if host.startswith("$") else hosts).add(host)
    sets = re.findall(r"\bset\s+\$(\w+)\s+([^\s;]+)\s*;", lines)
    hosts |= {value for name, value in sets if f"${name}" in used}
    hosts |= used - {f"${name}" for name, _ in sets}  # an address from elsewhere
    return hosts | set(re.findall(r"^\s*server\s+([\w.-]+):\d+", lines, re.MULTILINE))


@pytest.mark.parametrize(
    ("configuration", "hosts"),
    [
        ("proxy_pass http://api:9000;", {"api"}),
        ("set $u ray; proxy_pass http://$u:8265/;", {"ray"}),
        ("#   set $u ray;\n#   proxy_pass http://$u;", {"ray"}),
        ("proxy_pass http://$host;", {"$host"}),
        ("upstream x {\n  server inference_worker:8000;\n}", {"inference_worker"}),
        ("grpc_pass jaeger_ui:16685;", {"jaeger_ui"}),
    ],
)
@pytest.mark.invariant("INV-ARC-05")
def test_the_check_reads_where_a_proxy_passes_a_request(configuration, hosts):
    assert proxy_upstreams(configuration) == hosts


@pytest.mark.invariant("INV-ARC-05")
def test_no_shipped_proxy_passes_a_caller_to_what_asks_for_no_credential(code_root):
    configurations = [
        path
        for path in sorted(code_root.rglob("*.conf"))
        if "nginx" in path.name and "tests" not in path.relative_to(code_root).parts
    ]
    packaged = code_root / "packages/platform/projectdavid_platform/docker/nginx"
    assert packaged / "nginx.conf" in configurations, "the shipped proxy is not found"
    for path in configurations:
        found = proxy_upstreams(path.read_text(encoding="utf-8"))
        assert found, path
        assert found <= PROXY_UPSTREAMS, f"{path}: {found - PROXY_UPSTREAMS}"


@pytest.mark.invariant("INV-ARC-05")
def test_the_setup_tool_and_a_joining_worker_publish_to_this_host(
    monkeypatch, tmp_path
):
    from projectdavid_platform import start_orchestration
    from src.api.entities_api.cli.docker_manager import DockerManager

    commands = []
    tool = DockerManager.__new__(DockerManager)
    tool.log = SimpleNamespace(info=print, warning=print, error=print)
    tool._has_docker = lambda: True
    tool._is_container_running = lambda name: False
    tool._is_image_present = lambda image: True
    tool._has_nvidia_support = lambda: False
    tool._run_command = lambda command, **kwargs: commands.append(command)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    tool._start_ollama()

    worker = start_orchestration.WorkerNodeOrchestrator(
        head_ip="192.0.2.1",
        ray_port=10001,
        serve_port=8000,
        hf_cache_path=str(tmp_path / "hf"),
        shared_path=str(tmp_path / "shared"),
        pull=False,
        verbose=False,
    )
    monkeypatch.setattr(start_orchestration.shutil, "which", lambda name: name)
    monkeypatch.setattr(worker, "_check_nvidia", lambda: True)
    monkeypatch.setattr(worker, "_verify_head_reachable", lambda: True)
    monkeypatch.setattr(worker, "_run_command", lambda cmd, **k: commands.append(cmd))
    worker.join()

    published = [
        command[index + 1]
        for command in commands
        for index, part in enumerate(command)
        if part in ("-p", "--publish")
    ]
    assert published == ["127.0.0.1:11434:11434", "127.0.0.1:8000:8000"]


def load_inference_worker(monkeypatch):
    """Core's model server with Ray and vLLM stood in for."""
    served = []
    for name, members in {
        "ray": {
            "serve": SimpleNamespace(
                deployment=lambda **_: lambda cls: cls,
                run=lambda app, **kwargs: served.append(app),
            )
        },
        "vllm": {"SamplingParams": SimpleNamespace},
    }.items():
        module = types.ModuleType(name)
        vars(module).update(members)
        monkeypatch.setitem(sys.modules, name, module)
    name = "src.api.training.inference_worker"
    monkeypatch.delitem(sys.modules, name, raising=False)
    server = importlib.import_module(name)
    monkeypatch.delitem(sys.modules, name)
    return server, served


@pytest.mark.invariant("INV-TRN-03")
@pytest.mark.parametrize(
    ("asked", "adapted"),
    [
        ("ftm_mine", True),
        ("vllm/ftm_mine", True),
        ("dep_abc", True),
        ("vllm/vllm_dep_abc", True),
        ("unsloth/base-model", False),
        ("ftm_other", False),
        ("vllm_dep_other", False),
        ("", False),
    ],
)
def test_the_model_server_serves_an_adapter_only_under_its_own_id(
    monkeypatch, asked, adapted
):
    server, served = load_inference_worker(monkeypatch)
    bound = {}

    class Model:
        @classmethod
        def options(cls, **kwargs):
            return cls

        @classmethod
        def bind(cls, **kwargs):
            bound.update(kwargs)
            return cls

    monkeypatch.setattr(server, "VLLMDeployment", Model, raising=True)
    reconciler = server.InferenceReconciler.__new__(server.InferenceReconciler)
    reconciler._active = {}
    reconciler._resolve_model_endpoint = lambda db, base: "unsloth/base-model"
    dep = SimpleNamespace(
        id="dep_abc",
        base_model_id="bm_base",
        fine_tuned_model_id="ftm_mine",
        fine_tuned_model=SimpleNamespace(storage_path="adapters/mine"),
        gpu_memory_utilization=None,
    )
    reconciler._deploy(SimpleNamespace(commit=lambda: None), dep)
    assert served, "nothing was deployed"
    monkeypatch.undo()
    server, _ = load_inference_worker(monkeypatch)

    used = []

    async def generate(*args, lora_request=None, **kwargs):
        used.append(lora_request)
        yield SimpleNamespace(outputs=[])

    deployment = object.__new__(server.VLLMDeployment)
    deployment.model_endpoint = bound["model_endpoint"]
    deployment.deployment_id = bound["deployment_id"]
    deployment._lora_requests = dict.fromkeys(bound["lora_modules"], "adapter")
    deployment.engine = SimpleNamespace(generate=generate)

    async def body():
        return {"prompt": "Say hello.", "model": asked}

    asyncio.run(deployment(SimpleNamespace(json=body)))
    assert used == ["adapter" if adapted else None]


@pytest.mark.invariant("INV-TRN-03")
def test_the_model_server_takes_a_deleted_models_deployment_down(db, make, monkeypatch):
    from projectdavid_orm.projectdavid_orm.models import (
        BaseModel,
        FineTunedModel,
        InferenceDeployment,
    )
    from sqlalchemy.orm import sessionmaker

    server, _ = load_inference_worker(monkeypatch)
    base = make._add(BaseModel(id="bm_served", name="base", endpoint="org/base"))
    rows = {}
    for name, deleted in (("kept", None), ("gone", 1)):
        model = make._add(
            FineTunedModel(
                id=f"ftm_{name}",
                user_id=make.user().id,
                name=name,
                base_model="org/base",
                storage_path=f"models/ftm_{name}",
                deleted_at=deleted,
            )
        )
        rows[name] = make._add(
            InferenceDeployment(
                id=f"dep_{name}",
                node_id="node",
                base_model_id=base.id,
                fine_tuned_model_id=model.id,
                status="active",
                internal_hostname="http://inference_worker:8000/x",
            )
        )
    reconciler = server.InferenceReconciler()
    reconciler._SessionLocal = sessionmaker(bind=db.get_bind())
    running = {"vllm_dep_kept": "RUNNING", "vllm_dep_gone": "RUNNING"}
    removed = []

    def delete(name):
        removed.append(name)
        running.pop(name)

    reconciler._get_serve_applications = lambda: dict(running)
    reconciler._application_status = lambda application: application
    reconciler._delete_deployment = delete
    reconciler._gpu_capacity_available = lambda dep: True

    reconciler.reconcile()
    reconciler.reconcile()

    db.expire_all()
    assert removed == ["vllm_dep_gone"]
    assert str(rows["gone"].status.value) == "cancelled"
    assert str(rows["kept"].status.value) == "active"


def takes_of_the_host(name: str, service) -> list[str]:
    """What a service is given of the host that its job does not need."""
    found = [
        f"mounts {volume}"
        for volume in service.get("volumes") or []
        if "docker.sock" in str(volume)
    ]
    if service.get("privileged"):
        found.append("runs privileged")
    found += [
        f"joins the host's {key}"
        for key in ("network_mode", "pid", "ipc", "userns_mode", "uts")
        if service.get(key) == "host"
    ]
    # The sandbox drops every capability and takes back its supervisor's (INV-SBX-09 pins them).
    keeps_only = name == "sandbox" and service.get("cap_drop") == ["ALL"]
    if service.get("cap_add") and name not in NETWORK_PLANES and not keeps_only:
        found.append(f"adds {service['cap_add']}")
    if service.get("devices"):
        found.append(f"is given the devices {service['devices']}")
    if name != "sandbox" and any(
        "unconfined" in str(option) for option in service.get("security_opt") or []
    ):
        found.append("runs without a security profile")
    if service.get("env_file") and name not in WHOLE_ENV_FILE:
        found.append(f"receives the whole {service['env_file']}")
    return found


@pytest.mark.invariant("INV-ARC-07")
def test_no_shipped_service_takes_more_of_the_host_than_its_job_needs(code_root):
    found, checked = [], set()
    for relative, name, service in every_service(code_root):
        checked.add(name)
        found += [
            f"{relative}: {name} {what}" for what in takes_of_the_host(name, service)
        ]
    assert {"inference-worker", "training-worker", "training-api"} <= checked, checked
    assert not found, "\n".join(found)


def _module_file(code_root, module: str):
    base = code_root / "apps/core" / module.replace(".", "/")
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def modules_run(code_root, entry_points) -> set:
    """The training modules that a service imports, from its entry points on."""
    seen, pending = set(), [code_root / entry for entry in entry_points]
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            else:
                continue
            for name in names:
                if name.startswith("src.api.training"):
                    found = _module_file(code_root, name)
                    pending += [found] if found else []
                elif name.startswith("projectdavid_services"):
                    storage = "packages/services/src/projectdavid_services/storage"
                    pending += sorted((code_root / storage).glob("*.py"))
    return seen


def settings_named(code_root, service: str) -> set[str]:
    """Every name that the code of a service could read a setting by."""
    python, shell = ENTRY_POINTS[service]
    named = {
        node.value
        for path in modules_run(code_root, python)
        for node in ast.walk(ast.parse(path.read_bytes()))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    for script in shell:
        text = (code_root / script).read_text(encoding="utf-8")
        named |= set(re.findall(r"\$\{?([A-Z_][A-Z0-9_]*)", text))
    return named


@pytest.mark.invariant("INV-ARC-07")
def test_a_training_or_inference_service_receives_only_settings_that_it_reads(
    code_root,
):
    found, checked = [], set()
    for relative, name, service in every_service(code_root):
        if name not in ENTRY_POINTS:
            continue
        checked.add(name)
        unread = (
            set(environment(service)) - settings_named(code_root, name)
        ) - LIBRARY_SETTINGS
        if unread:
            found.append(
                f"{relative}: {name} receives {sorted(unread)}, which nothing in it reads"
            )
    assert checked == set(ENTRY_POINTS), checked
    assert not found, "\n".join(found)


@pytest.mark.invariant("INV-TRN-10")
def test_a_teardown_ends_only_when_ray_serve_has_let_go(db, make, monkeypatch):
    from projectdavid_orm.projectdavid_orm.models import (
        BaseModel,
        InferenceDeployment,
    )
    from sqlalchemy.orm import sessionmaker

    server, _ = load_inference_worker(monkeypatch)
    base = make._add(BaseModel(id="bm_torn", name="base", endpoint="org/base"))
    row = make._add(
        InferenceDeployment(
            id="dep_torn",
            node_id="node",
            base_model_id=base.id,
            status="cancelling",
            internal_hostname="http://inference_worker:8000/x",
        )
    )
    reconciler = server.InferenceReconciler()
    reconciler._SessionLocal = sessionmaker(bind=db.get_bind())
    running, free = {"vllm_dep_torn": "RUNNING"}, [False]
    reconciler._get_serve_applications = lambda: dict(running)
    reconciler._application_status = lambda application: application
    reconciler._delete_deployment = lambda name: running.update({name: "DELETING"})
    reconciler._gpu_capacity_available = lambda dep: free[0]

    def status():
        reconciler.reconcile()
        db.expire_all()
        return str(row.status.value)

    assert status() == "cancelling"  # asked to delete
    assert status() == "cancelling"  # still deleting
    running.clear()
    assert status() == "cancelling"  # gone, its GPU not yet free
    free[0] = True
    assert status() == "cancelled"
