"""What a deployment takes from a release for a runtime that its operator keeps by hand
(``projectdavid_platform.runtime_deployment``): the services that the operator named, and nothing
of any other."""

import json
from pathlib import Path

import pytest
import yaml

from projectdavid_platform import __version__
from projectdavid_platform import runtime_deployment as module
from projectdavid_platform.runtime_reconcile import load_compose

PACKAGE = Path(module.__file__).parent
FIXTURES = Path(__file__).parent / "fixtures"
#: The proxy's configuration as an earlier release shipped it, with its routes to Ray and Jaeger.
SHIPPED = (FIXTURES / "nginx-shipped-open.conf").read_text(encoding="utf-8")
SECRET = "a-value-that-no-answer-holds"  # nosec B105 - the tests look for it


def by_hand() -> str:
    """The stack as an operator keeps it who took no definition for a while: no service has an end
    to its log or its memory, the API misses a setting, and one service is not there at all.
    """
    stack = load_compose((PACKAGE / "docker-compose.yml").read_text(encoding="utf-8"))
    services = stack["services"]
    for service in services.values():
        for later in ("logging", "mem_limit", "labels"):
            service.pop(later, None)
    del services["jaeger"]
    environment = services["api"]["environment"]
    missing = ("DATABASE_URL=", "QDRANT_API_KEY=", "INGESTION_QUERY_URL=")
    environment[:] = [entry for entry in environment if not entry.startswith(missing)]
    environment.append(f"DATABASE_URL=mysql+pymysql://api:{SECRET}@db:3306/entities")
    return yaml.safe_dump(stack)


@pytest.fixture
def runtime(tmp_path):
    """A folder with the files of a runtime of an earlier release."""
    for name, text in (
        ("docker-compose.yml", by_hand()),
        ("docker/nginx/nginx.conf", SHIPPED),
        ("docker/otel/otel-config.yaml", "receivers: {}\n"),
    ):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def files(folder):
    return {
        str(path.relative_to(folder)): path.read_text(encoding="utf-8")
        for path in folder.rglob("*")
        if path.is_file()
    }


def overlay(runtime):
    return load_compose((runtime / module.OVERLAY).read_text(encoding="utf-8"))


def test_only_the_named_services_get_the_definitions_of_the_release(runtime):
    before = files(runtime)
    said = module.take(runtime, ["nginx"])
    assert set(overlay(runtime)) == {"services"}
    assert set(overlay(runtime)["services"]) == {"nginx"}
    # Its configuration is the release's own now, beside the file that stays as it was.
    copy = runtime / ".projectdavid-reconciled.nginx.conf"
    shipped = (PACKAGE / "docker/nginx/nginx.conf").read_text("utf-8")
    assert copy.read_text("utf-8").partition("\n")[2] == shipped
    mounted = overlay(runtime)["services"]["nginx"]["volumes"]
    assert mounted == [f"./{copy.name}:/etc/nginx/nginx.conf:ro"]
    assert {name: files(runtime)[name] for name in before} == before
    assert set(files(runtime)) - set(before) == {module.OVERLAY, copy.name}

    assert said["release"] == __version__
    assert set(said["taken"]) == {"nginx"}
    assert {"volumes", "mem_limit", "logging"} <= set(said["taken"]["nginx"])
    # The rest is the operator's to take, and named: a service that is there, and one that is new.
    assert {"mem_limit", "logging"} <= set(said["left"]["redis"])
    assert said["left"]["jaeger"] == ["a new service"]
    assert "nginx" not in said["left"]


def test_the_same_question_gets_the_same_overlay(runtime):
    module.take(runtime, ["nginx", "otel-collector"])
    once = files(runtime)
    module.take(runtime, ["otel-collector", "nginx"])
    assert set(files(runtime)) == set(once)
    assert overlay(runtime) == load_compose(once[module.OVERLAY])
    assert set(overlay(runtime)["services"]) == {"nginx", "otel-collector"}


def test_a_configuration_that_the_operator_wrote_is_left_and_named(runtime):
    own = runtime / "docker/nginx/nginx.conf"
    own.write_text(SHIPPED + "# mine\n", encoding="utf-8")
    said = module.take(runtime, ["nginx"])
    assert "volumes" not in overlay(runtime)["services"]["nginx"]
    assert not list(runtime.glob(".projectdavid-reconciled.nginx*"))
    assert any("nginx.conf" in warning for warning in said["warnings"])


def test_an_answer_holds_names_and_no_value(runtime, capsys):
    assert module.main([str(runtime), "--services", "api,nginx"]) == 0
    answered = capsys.readouterr()
    assert answered.err == ""
    said = json.loads(answered.out)
    assert answered.out.count("\n") == 1 and SECRET not in answered.out
    settings = said["taken"]["api"]
    environment = [name for name in settings if name.startswith("environment ")]
    assert environment and not any("=" in name for name in settings)
    # What Compose will not go on without is asked of the operator by its name.
    assert said["asks"] == ["QDRANT_API_KEY"]


@pytest.mark.parametrize(
    "services, reason",
    [
        ("nginx,nowhere", "nowhere is no service of this runtime"),
        ("api", "api needs something-new, which this runtime does not have"),
    ],
)
def test_what_the_runtime_lacks_is_refused_and_nothing_is_written(
    runtime, capsys, monkeypatch, services, reason
):
    if services == "api":
        needs = {"services": {"api": {"depends_on": {"something-new": {}}}}}
        monkeypatch.setattr(module, "runtime_additions", lambda **_: (needs, []))
    before = files(runtime)
    assert module.main([str(runtime), "--services", services]) == 1
    answered = capsys.readouterr()
    assert answered.out == "" and reason in answered.err
    assert files(runtime) == before


def test_networks_and_volumes_come_only_with_a_service_that_uses_them(
    runtime, monkeypatch
):
    additions = {
        "services": {
            "redis": {"volumes": ["kept:/data", "./own:/own"], "networks": ["inner"]},
            "nginx": {"networks": {"outer": {}}},
        },
        "volumes": {"kept": None, "other": None},
        "networks": {"inner": {"internal": True}, "outer": None},
    }
    monkeypatch.setattr(module, "runtime_additions", lambda **_: (additions, []))
    module.take(runtime, ["redis"])
    assert overlay(runtime) == {
        "services": {"redis": additions["services"]["redis"]},
        "volumes": {"kept": None},
        "networks": {"inner": {"internal": True}},
    }


def test_a_runtime_that_has_everything_gets_no_overlay(runtime, monkeypatch):
    monkeypatch.setattr(module, "runtime_additions", lambda **_: ({}, []))
    assert module.take(runtime, ["nginx"])["taken"] == {}
    assert not (runtime / module.OVERLAY).exists()
