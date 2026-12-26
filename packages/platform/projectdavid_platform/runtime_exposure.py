"""Exposure that earlier releases shipped, closed when an existing runtime is upgraded.

Earlier compose files published MySQL and Redis on every interface of the host and started Redis
and Qdrant without a credential. An operator's files are never edited (FR-007). Where a local value
is still exactly what a release shipped, the generated overlay replaces it; anything else is the
operator's own and is left, with a warning that names it. Nothing here publishes a port that the
local file does not.

A credential is added only where every client can present it: an upgrade that locked a running
stack out of its own data would be worse than the warning it gets instead.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

#: The address that earlier releases gave Redis's clients: no password.
OPEN_REDIS_URL = "redis://redis:6379/0"

#: The port lists that earlier releases shipped, which published beyond this host.
SHIPPED_OPEN_PORTS = {
    "db": ("3307:3306", "3308:3306"),
    "redis": ("6379:6379",),
}

#: A port of one of these that the operator publishes beyond this host is named in a warning.
WARN_IF_PUBLIC = ("db", "qdrant", "redis")

UPGRADE_NOTES = "See the upgrade notes of specs/001-platform-baseline/plan.md."


class Override(list):
    """A list that replaces the local one (Compose's ``!override``) instead of adding to it."""


def environment(service: Any) -> dict[str, str]:
    """A service's environment as a mapping, whichever form the compose file uses."""
    values = (service or {}).get("environment") or {}
    if isinstance(values, Mapping):
        return {str(k): "" if v is None else str(v) for k, v in values.items()}
    found = {}
    for item in values:
        name, _, value = str(item).partition("=")
        found[name] = value
    return found


def _drop_environment(service: dict, name: str) -> None:
    values = service.get("environment")
    if isinstance(values, Mapping):
        values.pop(name, None)
    elif isinstance(values, list):
        service["environment"] = [
            item for item in values if str(item).partition("=")[0] != name
        ]


def _set_environment(service: dict, name: str, value: str) -> None:
    values = service.get("environment")
    if isinstance(values, Mapping):
        values[name] = value
    else:
        _drop_environment(service, name)
        service.setdefault("environment", []).append(f"{name}={value}")


def _reaches_stack_redis(url: str) -> bool:
    """Whether a client address is, or may be, the stack's own Redis."""
    if not url or "${" in url:
        return True  # taken from elsewhere: unknown, so treated as the stack's
    try:
        return urlsplit(url).hostname == "redis"
    except ValueError:
        return True


def _redis_password(
    desired: dict, current: Mapping, replacements: dict, warnings: list[str]
) -> None:
    wanted = environment(desired.get("api")).get("REDIS_URL", "")
    if "redis" not in desired or "${REDIS_PASSWORD}" not in wanted:
        return
    server = current.get("redis") or {}
    if "--requirepass" in str(server.get("command", "")):
        return  # it asks for a password already
    others = sorted(
        name
        for name, service in current.items()
        if "REDIS_URL" in environment(service)
        and environment(service)["REDIS_URL"] not in (OPEN_REDIS_URL, wanted)
        and _reaches_stack_redis(environment(service)["REDIS_URL"])
    )
    if not others and not {"command", "entrypoint"} & set(server):
        for name, service in current.items():
            if environment(service).get("REDIS_URL") != OPEN_REDIS_URL:
                continue
            if name in desired and "REDIS_URL" not in environment(desired[name]):
                continue  # the release gives this service no Redis address
            replacements.setdefault(name, {})["environment"] = {"REDIS_URL": wanted}
        return
    # Nothing that needs the password may be added.
    desired["redis"].pop("command", None)
    for name, service in desired.items():
        if "REDIS_URL" not in environment(service):
            continue
        if name in current:
            _drop_environment(service, "REDIS_URL")
        else:
            _set_environment(service, "REDIS_URL", OPEN_REDIS_URL)
    reason = (
        f"the Redis address of {', '.join(others)} is your own"
        if others
        else "its command is your own"
    )
    warnings.append(
        f"Redis still asks for no password: {reason}. Give the redis service "
        f"--requirepass and its clients the password in REDIS_URL. {UPGRADE_NOTES}"
    )


def _qdrant_key(desired: dict, current: Mapping, warnings: list[str]) -> None:
    if "QDRANT__SERVICE__API_KEY" not in environment(desired.get("qdrant")):
        return
    if "QDRANT__SERVICE__API_KEY" in environment(current.get("qdrant")):
        return
    # The additive merge gives the server its key and each client the same one. An image of
    # another release may not send it, and would then be refused by its own store.
    behind = sorted(
        name
        for name in ("api", "ingestion-worker")
        if name in current
        and name in desired
        and (
            current[name].get("image") != desired[name].get("image")
            or "build" in current[name]
        )
    )
    keyed = any("QDRANT_API_KEY" in environment(s) for s in current.values())
    if not behind and not keyed:
        return
    _drop_environment(desired["qdrant"], "QDRANT__SERVICE__API_KEY")
    for service in desired.values():
        _drop_environment(service, "QDRANT_API_KEY")
    if behind:
        images = ", ".join(sorted({str(desired[n].get("image")) for n in behind}))
        warnings.append(
            f"Qdrant still asks for no key: {', '.join(behind)} run another image than "
            f"this release's ({images}). Move the image tags, then run pdavid again. "
            f"{UPGRADE_NOTES}"
        )


def _on_this_host_only(mapping: Any) -> bool:
    if isinstance(mapping, Mapping):
        return str(mapping.get("host_ip", "")) in ("127.0.0.1", "::1")
    return str(mapping).startswith(("127.0.0.1:", "[::1]:"))


def _close_ports(
    desired: dict,
    current: Mapping,
    replacements: dict,
    warnings: list[str],
    supports_override: Callable[[], bool],
) -> None:
    for name, service in current.items():
        if "ports" not in service:
            # An upgrade never publishes what the local file does not.
            (desired.get(name) or {}).pop("ports", None)
            continue
        wanted = (desired.get(name) or {}).get("ports")
        local = tuple(str(port) for port in service["ports"] or ())
        if wanted and local == SHIPPED_OPEN_PORTS.get(name):
            if supports_override():
                replacements.setdefault(name, {})["ports"] = Override(wanted)
            else:
                warnings.append(
                    f"{name} is published beyond this host. Docker Compose older than "
                    f"2.24.4 cannot change that from an overlay: set its ports to "
                    f"{', '.join(map(str, wanted))} in your compose file."
                )
        elif name in WARN_IF_PUBLIC and not all(
            _on_this_host_only(port) for port in service["ports"] or ()
        ):
            warnings.append(
                f"{name} publishes {', '.join(local)}, beyond this host. Publish it on "
                f"127.0.0.1 unless you mean others to reach it. {UPGRADE_NOTES}"
            )


def close_exposure(
    desired_services: dict,
    current_services: Mapping,
    *,
    supports_override: Callable[[], bool],
) -> tuple[dict, list[str]]:
    """What an existing runtime's overlay must replace, and what its operator must be told.

    ``desired_services`` (the packaged file's) is changed in place: what must not be added to
    this runtime is taken out of it before the additive merge.
    """
    replacements: dict = {}
    warnings: list[str] = []
    current = {k: v or {} for k, v in (current_services or {}).items()}
    _redis_password(desired_services, current, replacements, warnings)
    _qdrant_key(desired_services, current, warnings)
    _close_ports(desired_services, current, replacements, warnings, supports_override)
    return replacements, warnings


def apply_replacements(additions: dict, replacements: Mapping) -> None:
    """Write the replaced values into the overlay's additions."""
    for name, values in replacements.items():
        service = additions.setdefault("services", {}).setdefault(name, {})
        for key, value in values.items():
            if key == "environment":
                for variable, setting in value.items():
                    _set_environment(service, variable, setting)
            else:
                service[key] = value


__all__ = [
    "OPEN_REDIS_URL",
    "Override",
    "apply_replacements",
    "close_exposure",
    "environment",
]
