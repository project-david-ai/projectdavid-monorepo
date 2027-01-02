"""What a container of the shipped stack may keep of its log and take of its host: INV-ARC-20."""

import hashlib
import importlib
import re

import pytest
import yaml
from invariant_support import NOT_SHIPPED, every_compose_document

#: The services that have no ceiling of memory until their operator sets one, and what their need
#: follows. Every other service has one by default.
UNBOUNDED = {
    "db": "the operator's data",
    "qdrant": "the operator's data",
    "redis": "the operator's data",
    "coding-egress": "its cache, whose size is a setting",
    "inference-worker": "the models that it serves",
    "training-worker": "the models that it trains",
    "ollama": "the models that it serves",
    "vllm": "the models that it serves",
}
#: The sandbox's ceiling has a name of its own (INV-SBX-20).
NAMED = {"sandbox": "SANDBOX_SERVICE_MEMORY_LIMIT"}


def _services(code_root):
    """Every service that a shipped file starts; a part that an overlay adds to one starts none."""
    return [
        (name, service, held)
        for name, document in every_compose_document(code_root).items()
        for service, held in (document.get("services") or {}).items()
        if held and ({"image", "build"} & set(held))
    ]


@pytest.mark.invariant("INV-ARC-20")
def test_every_service_has_a_bounded_log_and_starts_again_by_itself(code_root):
    found = _services(code_root)
    assert len(found) > 60
    for name, service, held in found:
        label = f"{name}, {service}"
        assert held.get("restart") in ("always", "unless-stopped"), label
        assert held.get("logging") == {
            "driver": "json-file",
            "options": {
                "max-size": "${CONTAINER_LOG_MAX_SIZE:-50m}",
                "max-file": "${CONTAINER_LOG_MAX_FILES:-3}",
            },
        }, label


@pytest.mark.invariant("INV-ARC-20")
def test_every_service_has_a_ceiling_of_memory_or_a_reason_for_none(code_root):
    ceilings = {}
    for name, service, held in _services(code_root):
        written = re.fullmatch(r"\$\{([A-Z_]+):-(0|\d+[mg])\}", held.get("mem_limit", ""))
        assert written, f"{name}, {service}: {held.get('mem_limit')!r}"
        expected = NAMED.get(service) or service.upper().replace("-", "_") + "_MEMORY_LIMIT"
        assert written[1] == expected
        ceilings.setdefault(service, set()).add(written[2])
        # Two ceilings, or one below what is reserved, and Compose refuses the service.
        assert "limits" not in ((held.get("deploy") or {}).get("resources") or {})
    assert all(len(values) == 1 for values in ceilings.values()), ceilings
    assert {service for service, values in ceilings.items() if values == {"0"}} == set(UNBOUNDED)


@pytest.mark.invariant("INV-ARC-20")
def test_the_settings_are_in_the_examples_that_an_operator_reads(code_root):
    examples = [
        "packages/platform/projectdavid_platform/.env.example",
        "apps/core/.env.example",
        "apps/core/env.example",
    ]
    shipped = {
        service: held["mem_limit"]
        for name, service, held in _services(code_root)
        if name == "packages/platform/projectdavid_platform/docker-compose.yml"
    }
    for example in examples:
        text = (code_root / example).read_text(encoding="utf-8")
        assert "\n# CONTAINER_LOG_MAX_SIZE=50m\n# CONTAINER_LOG_MAX_FILES=3\n" in text
        named = dict(re.findall(r"^# ([A-Z_]+)_MEMORY_LIMIT=(\w+)$", text, re.MULTILINE))
        assert {"API", "INGESTION_WORKER", "DB", "QDRANT", "REDIS"} <= set(named)
        for variable, value in named.items():
            if variable == "SANDBOX_SERVICE":
                continue
            service = variable.lower().replace("_", "-")
            assert shipped[service] == f"${{{variable}_MEMORY_LIMIT:-{value}}}", example


@pytest.mark.invariant("INV-ARC-20")
def test_the_collector_writes_no_trace_into_its_log(code_root):
    found = sorted(code_root.glob("**/docker/otel/otel-config.yaml"))
    shipped = [path for path in found if not NOT_SHIPPED & set(path.relative_to(code_root).parts)]
    assert len(shipped) == 3
    for path in shipped:
        told = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert set(told["exporters"]) == {"otlp/jaeger"}
        assert [line["exporters"] for line in told["service"]["pipelines"].values()] == [
            ["otlp/jaeger"]
        ]


@pytest.mark.invariant("INV-ARC-20")
def test_an_upgrade_takes_the_collector_of_an_earlier_release_to_this_one(code_root, tmp_path):
    """Its file is replaced while it is still a release's own, and the container is recreated."""
    platform = code_root / "packages/platform"
    exposure = importlib.import_module("projectdavid_platform.runtime_exposure")
    packaged = platform / "projectdavid_platform/docker/otel/otel-config.yaml"
    current = packaged.read_text(encoding="utf-8")
    earlier = platform / "tests/fixtures/otel-shipped-printing.yaml"
    service = {"volumes": ["./otel.yaml:/etc/otel-config.yaml"]}

    def upgraded(text):
        (tmp_path / "otel.yaml").write_text(text, encoding="utf-8")
        replaced, warnings = {}, []
        exposure.replace_shipped(
            tmp_path, {"otel-collector": service}, exposure.COLLECTOR, current, replaced, warnings
        )
        assert warnings == []
        return replaced.get("otel-collector")

    found = upgraded(earlier.read_text(encoding="utf-8"))
    digest = hashlib.sha256(current.encode("utf-8")).hexdigest()
    assert found["labels"] == [f"projectdavid.otel-config={digest[:12]}"]
    mounted = found["volumes"][0].split(":")[0]
    assert (tmp_path / mounted).read_text(encoding="utf-8").endswith(current)
    compose = yaml.safe_load((platform / "docker-compose.yml").read_text(encoding="utf-8"))
    assert compose["services"]["otel-collector"]["labels"] == found["labels"]
    assert upgraded(current) is None and upgraded(current + "# mine\n") is None


@pytest.mark.invariant("INV-ARC-20")
def test_an_upgrade_bounds_an_older_stack_and_says_nothing_twice(code_root, tmp_path):
    reconcile = importlib.import_module("projectdavid_platform.runtime_reconcile")
    packaged = (code_root / "packages/platform/docker-compose.yml").read_text(encoding="utf-8")
    own = {
        "api": {"image": "core:1", "logging": {"driver": "local"}},
        "nginx": {"image": "nginx:1", "deploy": {"resources": {"limits": {"memory": "1g"}}}},
        "jaeger": {"image": "jaeger:1", "mem_reservation": "3g"},
        "router": {"image": "router:1", "mem_limit": "64m"},
        "db": {"image": "mysql:8"},
    }
    (tmp_path / "docker-compose.yml").write_text(yaml.safe_dump({"services": own}))
    overlay = tmp_path / "overlay.yml"
    reconcile.reconcile_compose(
        packaged_compose=packaged,
        local_compose=tmp_path / "docker-compose.yml",
        overlay_path=overlay,
    )
    added = reconcile.load_compose(overlay.read_text(encoding="utf-8"))["services"]
    shipped = reconcile.load_compose(packaged)["services"]
    for service, missing in {
        "api": {"logging"},
        "nginx": {"mem_limit"},
        "jaeger": {"mem_limit"},
        "router": {"mem_limit"},
        "db": set(),
    }.items():
        for key in ("logging", "mem_limit"):
            if key in missing:
                assert key not in added[service], service
            else:
                assert added[service][key] == shipped[service][key], service
