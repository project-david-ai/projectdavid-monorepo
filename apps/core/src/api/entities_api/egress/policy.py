"""Who gets network in a coding session, and to which hosts (spec 016 phase 2b).

Core's side of contracts/egress-and-abuse.md, sections 1 and 4: the operator's switch and owner
gates, the default and deny lists, the owner's additions in a declaration, and the session's
EgressPolicy that Core's admission answers to the sandbox service (INV-COD-14). Nothing here
comes from a request, a tool call or the model: the declaration is the Run's snapshot, and the
rest is the operator's settings, read when a session opens.

Standard library only. A setting that is not valid turns network off for every session, and the
log names the setting, never its value.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Mapping, Optional

from src.api.entities_api.outbound.hosts import (
    DEFAULT_HOSTS,
    HostList,
    HostListError,
    exact_name,
    parse_entries,
)
from src.api.entities_api.outbound.private import (
    PrivateOrigins,
    PrivateOriginsError,
    parse_private_origins,
)

from .credentials import MAX_DECLARED, MAX_STORED

log = logging.getLogger(__name__)

NONE = "none"
ALLOWLIST = "allowlist"
LEVELS = (NONE, ALLOWLIST)
DEFAULT_MAX_OWNER_HOSTS = 20
#: The most entries a list of the operator may hold.
MAX_OPERATOR_ENTRIES = 1000
_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"", "0", "false", "no", "off"})

# Fixed texts of the declaration (contracts/coding-tools.md, section 1).
TEXT_NETWORK = "Network for coding sessions is not enabled."
TEXT_HOST_INVALID = "A host in allowed_hosts is not a valid host name."
TEXT_HOST_COUNT = "Too many hosts in allowed_hosts."
TEXT_HOST_DENIED = "A host in allowed_hosts is not allowed."
# Network credentials (tasks T047, contracts/network-credentials.md, section 3).
TEXT_CREDENTIAL_HOST = (
    "A host in credentials is not a valid host name, is not allowed or is not on the "
    "session's allow-list."
)
TEXT_CREDENTIAL_COUNT = "Too many hosts in credentials."
TEXT_CREDENTIALS_OFF = "Network credentials for coding sessions are not enabled."


class EgressConfigError(ValueError):
    """A network setting that is not valid. Its text names the setting, never a value."""


@dataclass(frozen=True)
class EgressConfig:
    enabled: bool = False
    owners: frozenset[str] = frozenset()
    every_owner: bool = False
    denied_owners: frozenset[str] = frozenset()
    default_hosts: HostList = HostList.of(DEFAULT_HOSTS)
    denied_hosts: HostList = HostList()
    max_owner_hosts: int = DEFAULT_MAX_OWNER_HOSTS
    #: The operator's private origins (tasks T058): their hosts join every session's list as
    #: the operator's own entries, marked, and only Core marks them.
    private_origins: PrivateOrigins = PrivateOrigins()
    #: The most network credentials one owner may store (tasks T047); 0 is off, and with it
    #: no declaration names a credential and the proxy is handed none.
    credentials: int = 0


OFF = EgressConfig()


def switch_from_env(environ: Mapping[str, str]) -> bool:
    value = (environ.get("CODING_EGRESS_ENABLED") or "").strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise EgressConfigError("CODING_EGRESS_ENABLED must be true or false.")


def _owners(raw: str | None, setting: str) -> tuple[frozenset[str], bool]:
    items = [item for item in re.split(r"[\s,]+", (raw or "").strip()) if item]
    every = "*" in items
    names = frozenset(item for item in items if item != "*")
    if any(len(name) > 256 or not name.isprintable() for name in names):
        raise EgressConfigError(f"{setting} holds an entry that is not an owner id.")
    return names, every


def _hosts(raw: str | None, setting: str, default: tuple[str, ...]) -> HostList:
    value = (raw or "").strip()
    if not value:
        return HostList.of(default)
    if value.lower() == "none":
        return HostList()
    try:
        entries = parse_entries(value, setting)
    except HostListError as error:
        raise EgressConfigError(str(error)) from None
    if len(entries) > MAX_OPERATOR_ENTRIES:
        raise EgressConfigError(f"{setting} holds too many entries.")
    return HostList.of(entries)


def egress_config_from_env(environ: Mapping[str, str]) -> EgressConfig:
    """The operator's settings, each read by its own name so that the deployment check finds
    it. Raises ``EgressConfigError``."""
    enabled = switch_from_env(environ)
    owners, every_owner = _owners(
        environ.get("CODING_EGRESS_OWNERS"), "CODING_EGRESS_OWNERS"
    )
    denied_owners, _every = _owners(
        environ.get("CODING_EGRESS_DENIED_OWNERS"), "CODING_EGRESS_DENIED_OWNERS"
    )
    default_hosts = _hosts(
        environ.get("CODING_EGRESS_DEFAULT_HOSTS"),
        "CODING_EGRESS_DEFAULT_HOSTS",
        DEFAULT_HOSTS,
    )
    denied_hosts = _hosts(
        environ.get("CODING_EGRESS_DENIED_HOSTS"), "CODING_EGRESS_DENIED_HOSTS", ()
    )
    raw_max = (environ.get("CODING_EGRESS_MAX_OWNER_HOSTS") or "").strip()
    if not raw_max:
        max_owner_hosts = DEFAULT_MAX_OWNER_HOSTS
    elif raw_max.isdecimal() and int(raw_max) <= MAX_OPERATOR_ENTRIES:
        # 0 lets owners add no host; it never means unlimited.
        max_owner_hosts = int(raw_max)
    else:
        raise EgressConfigError(
            "CODING_EGRESS_MAX_OWNER_HOSTS must be an integer from 0 to 1000."
        )
    try:
        private_origins = parse_private_origins(
            environ.get("CODING_EGRESS_PRIVATE_ORIGINS")
        )
    except PrivateOriginsError as error:
        raise EgressConfigError(str(error)) from None
    raw_credentials = (environ.get("CODING_EGRESS_CREDENTIALS") or "").strip()
    if not raw_credentials:
        credentials = 0
    elif raw_credentials.isdecimal() and int(raw_credentials) <= MAX_STORED:
        credentials = int(raw_credentials)
    else:
        raise EgressConfigError(
            f"CODING_EGRESS_CREDENTIALS must be an integer from 0 to {MAX_STORED}."
        )
    return EgressConfig(
        enabled=enabled,
        owners=owners,
        every_owner=every_owner,
        denied_owners=denied_owners,
        default_hosts=default_hosts,
        denied_hosts=denied_hosts,
        max_owner_hosts=max_owner_hosts,
        private_origins=private_origins,
        credentials=credentials,
    )


def egress_config(environ: Mapping[str, str] | None = None) -> EgressConfig:
    """The settings, or network off for everyone when one of them is not valid."""
    import os

    try:
        return egress_config_from_env(os.environ if environ is None else environ)
    except EgressConfigError as error:
        log.error("Network for coding sessions is off: %s", error)
        return OFF


def owner_permitted(config: EgressConfig, owner_id: Any) -> bool:
    """The operator's switch is on and the owner may turn network on (section 4)."""
    if not config.enabled or not isinstance(owner_id, str) or not owner_id:
        return False
    if owner_id in config.denied_owners:
        return False
    return config.every_owner or owner_id in config.owners


def declared_network(entry: Mapping[str, Any]) -> tuple[Any, Any]:
    """The declaration's ``network`` (default ``none``) and ``allowed_hosts`` (default none)."""
    return entry.get("network", NONE), entry.get("allowed_hosts")


def declaration_refusal(
    entry: Mapping[str, Any], *, owner_id: Any, config: EgressConfig
) -> Optional[str]:
    """The fixed text that refuses a declaration's network fields, or None (section 1).

    ``allowlist`` needs the switch on and the owner permitted; ``allowed_hosts`` comes only
    with ``allowlist`` and holds at most ``max_owner_hosts`` exact names, none on the deny list.
    ``credentials`` (tasks T047) comes only with ``allowlist`` too, needs the operator's setting,
    and holds at most ``MAX_DECLARED`` exact names, each on the list that the session gets.
    """
    network, hosts = declared_network(entry)
    credentials = entry.get("credentials")
    if network not in LEVELS:
        return TEXT_NETWORK
    if network == NONE:
        return (
            TEXT_NETWORK
            if hosts not in (None, []) or credentials not in (None, [])
            else None
        )
    if not owner_permitted(config, owner_id):
        return TEXT_NETWORK
    if hosts is not None:
        if not isinstance(hosts, list) or not all(exact_name(host) for host in hosts):
            return TEXT_HOST_INVALID
        if len(set(hosts)) > config.max_owner_hosts:
            return TEXT_HOST_COUNT
        if any(host in config.denied_hosts for host in hosts):
            return TEXT_HOST_DENIED
    if credentials is None:
        return None
    return credentials_refusal(credentials, hosts, config)


def credentials_refusal(
    credentials: Any, added: Any, config: EgressConfig
) -> Optional[str]:
    """The declaration's ``credentials``: exact names, few, each on the session's list (the
    operator's default list and private origins and the owner's additions, less the deny
    list) and none of them denied."""
    if credentials == []:
        return None
    if config.credentials <= 0:
        return TEXT_CREDENTIALS_OFF
    if not isinstance(credentials, list) or not all(
        exact_name(host) for host in credentials
    ):
        return TEXT_CREDENTIAL_HOST
    if len(set(credentials)) > MAX_DECLARED:
        return TEXT_CREDENTIAL_COUNT
    on_list = session_hosts(added, config)
    if any(host not in on_list or host in config.denied_hosts for host in credentials):
        return TEXT_CREDENTIAL_HOST
    return None


def normalised_hosts(hosts: Any) -> list[str]:
    """The owner's additions of a stored declaration, valid ones only, without repeats."""
    if not isinstance(hosts, list):
        return []
    return sorted({host for host in hosts if exact_name(host)})


def session_hosts(added: Any, config: EgressConfig) -> HostList:
    """The list of a session: the operator's default list, less the deny list, plus the hosts of
    the operator's private origins and the owner's additions, less the deny list, at most
    ``max_owner_hosts`` of the owner's."""
    kept = [
        host for host in normalised_hosts(added) if host not in config.denied_hosts
    ][: config.max_owner_hosts]
    listed = config.default_hosts.without(config.denied_hosts)
    private = [
        host for host in config.private_origins.hosts if host not in config.denied_hosts
    ]
    return HostList(
        frozenset(set(listed.names) | set(kept) | set(private)), listed.suffixes
    )


def session_policy(
    declaration: Optional[Mapping[str, Any]],
    *,
    owner_id: Any,
    config: EgressConfig,
) -> dict[str, Any]:
    """The session's EgressPolicy: ``{"network": "none"}``, or ``allowlist`` with its hosts.

    Computed when a session opens from the Run's snapshot and the operator's settings as they
    are then: a switch or a permission withdrawn later gives the next session no network, and a
    deny list changed later drops those hosts (section 4). The list is the operator's default
    list less the deny list, plus the hosts of the operator's private origins less the deny
    list, plus the owner's additions less the deny list, at most ``max_owner_hosts`` of them.
    The private origins' hosts are also named under ``private``, so that the egress proxy
    resolves them with their networks: a host is named there only because the operator lists
    it, never because an owner adds it (T058).
    """
    if not declaration or declaration.get("network") != ALLOWLIST:
        return {"network": NONE}
    if not owner_permitted(config, owner_id):
        return {"network": NONE}
    private = sorted(
        host for host in config.private_origins.hosts if host not in config.denied_hosts
    )
    hosts = session_hosts(declaration.get("allowed_hosts"), config)
    if not hosts:
        return {"network": NONE}
    policy: dict[str, Any] = {"network": ALLOWLIST, "hosts": hosts.entries()}
    if private:
        policy["private"] = private
    # The hosts whose requests carry the owner's credential (tasks T047): the declaration's,
    # the operator's setting on, each still on the list and not denied, as they are now.
    if config.credentials > 0:
        named = [
            host
            for host in normalised_hosts(declaration.get("credentials"))
            if host in hosts and host not in config.denied_hosts
        ][:MAX_DECLARED]
        if named:
            policy["credentials"] = named
    return policy
