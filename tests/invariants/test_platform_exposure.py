"""What the repository ships lets no caller on the network use a data store (INV-ARC-05).

Every compose file and generator is found by ``every_compose_document``, so that one added later
is checked too.
"""

from __future__ import annotations

import re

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
