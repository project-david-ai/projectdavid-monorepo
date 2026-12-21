"""The operator's git host (spec 016, tasks T072; contracts/git-push.md, section 11).

A deployment has one git host, which only the operator names, in one setting that Core's API and
the git proxy each read by its name: ``CODING_GIT_GITHUB_URL``, the host's exact HTTPS origin,
``https://github.com`` when it is left out. Every kind of host that it may name serves the same
GitHub App model (installation tokens narrowed to one repository, the app's sign-in, the REST API
of version 2022-11-28):

- ``https://github.com``, with its REST API at ``api.github.com``;
- a subdomain of GitHub Enterprise Cloud with data residency, ``https://<name>.ghe.com``, with
  its REST API at ``api.<name>.ghe.com``;
- any other exact host name, a GitHub Enterprise Server, with its REST API under ``/api/v3`` of
  the host itself.

A server may stand on the operator's private network. Principle VI lets the operator list, for
that exact origin, the networks where its addresses lie: ``CODING_GIT_GITHUB_NETWORKS``, a JSON
list of networks inside the private and shared ranges, as for the egress proxy's private origins
(tasks T058). The git proxy then resolves the host inside those networks only and its own rules
make an exception for exactly them; with no list, every address of the host must be public.
``CODING_GIT_GITHUB_CA_FILE`` is the operator's CA for a server's certificate, which the proxy and
Core's API trust beside the public roots, for that host only. github.com and GHE.com are public
hosts with public certificates: neither setting is accepted for them.

The host's name is at most 64 characters, the length of the host columns of an owner's link and
of a workspace's binding, which record the host they were made for (INV-COD-26). A setting that
is not valid names itself in the error, never its value.
"""

from __future__ import annotations

import json
import ssl
from dataclasses import dataclass, field
from typing import Mapping, Optional

from src.api.entities_api.outbound.private import (
    MAX_NETWORKS_PER_ORIGIN,
    IPNetwork,
    origin_host,
    private_network,
)

URL_SETTING = "CODING_GIT_GITHUB_URL"
NETWORKS_SETTING = "CODING_GIT_GITHUB_NETWORKS"
CA_SETTING = "CODING_GIT_GITHUB_CA_FILE"

GITHUB = "github.com"
#: GitHub Enterprise Cloud with data residency: ``<name>.ghe.com``, its API at ``api.<name>``.
DATA_RESIDENCY = ".ghe.com"
#: The REST API's path on a GitHub Enterprise Server.
SERVER_API_PREFIX = "/api/v3"
#: The length of the host columns of a link and a binding (the ORM's ``coding_git`` tables).
MAX_HOST_CHARS = 64
#: The largest file of the operator's CA certificates that is read.
MAX_CA_BYTES = 1024 * 1024

TEXT_URL = (
    f"{URL_SETTING} must be the https:// origin of github.com, of a GHE.com subdomain or of a "
    "GitHub Enterprise Server, with a host name of at most 64 characters."
)
TEXT_NETWORKS = (
    f"{NETWORKS_SETTING} must be a JSON list of at most {MAX_NETWORKS_PER_ORIGIN} networks "
    "inside the private and shared address ranges."
)
TEXT_PUBLIC_HOST = (
    f"{NETWORKS_SETTING} and {CA_SETTING} are only for a GitHub Enterprise Server."
)
TEXT_CA_PATH = f"{CA_SETTING} must be the absolute path of a file."
TEXT_CA = f"{CA_SETTING} is not a readable PEM file of CA certificates."


class GitHostError(ValueError):
    """A setting of the git host that is not valid; its text names the setting, never a value."""


@dataclass(frozen=True)
class GitHost:
    """Where the operator's git host is: its name (its web pages, its sign-in and git), its REST
    API, and for a server on a private network the networks of its addresses and the operator's
    CA."""

    host: str = GITHUB
    api_host: str = "api.github.com"
    api_prefix: str = ""
    networks: tuple[IPNetwork, ...] = ()
    ca_file: str = ""
    #: The CA file's certificates once they are read (Core's API at its start, the proxy as
    #: root); nothing for a public host.
    ca: bytes = field(default=b"", repr=False)

    @property
    def web(self) -> str:
        return f"https://{self.host}"

    @property
    def api(self) -> str:
        return f"https://{self.api_host}{self.api_prefix}"

    @property
    def server(self) -> bool:
        """A GitHub Enterprise Server: its REST API on the host itself, under ``/api/v3``."""
        return self.api_prefix == SERVER_API_PREFIX

    def exceptions(self) -> tuple[str, ...]:
        """The networks that the git proxy's own rules let through: a server's, or none."""
        return tuple(str(network) for network in self.networks)


GITHUB_COM = GitHost()


def placed(host: str) -> Optional[GitHost]:
    """The host's kind and its API, from its name alone; None for a name that is not a git host
    of its own (a name under github.com, or one under ghe.com that is not a subdomain).
    """
    if host == GITHUB:
        return GITHUB_COM
    if host.endswith("." + GITHUB) or host == DATA_RESIDENCY[1:]:
        return None
    if host.endswith(DATA_RESIDENCY):
        if host.count(".") != 2:
            # ``api.<name>.ghe.com`` and deeper names are not an enterprise's own subdomain.
            return None
        return GitHost(host=host, api_host="api." + host)
    return GitHost(host=host, api_host=host, api_prefix=SERVER_API_PREFIX)


def _networks(raw: Optional[str]) -> tuple[IPNetwork, ...]:
    value = (raw or "").strip()
    if not value:
        return ()
    try:
        loaded = json.loads(value)
    except ValueError:
        raise GitHostError(TEXT_NETWORKS) from None
    if (
        not isinstance(loaded, list)
        or not loaded
        or len(loaded) > MAX_NETWORKS_PER_ORIGIN
    ):
        raise GitHostError(TEXT_NETWORKS)
    networks: list[IPNetwork] = []
    for item in loaded:
        network = private_network(item)
        if network is None:
            raise GitHostError(TEXT_NETWORKS)
        if network not in networks:
            networks.append(network)
    networks.sort(key=lambda network: (network.version, network))
    return tuple(networks)


def host_from_env(environ: Mapping[str, str]) -> GitHost:
    """The operator's git host from its three settings, checked; the CA is not read here (see
    ``read_ca``). Raises ``GitHostError``."""
    raw = (environ.get(URL_SETTING) or "").strip()
    if not raw:
        found: Optional[GitHost] = GITHUB_COM
    else:
        name = origin_host(raw)
        found = (
            placed(name) if name is not None and len(name) <= MAX_HOST_CHARS else None
        )
    if found is None:
        raise GitHostError(TEXT_URL)
    networks = _networks(environ.get(NETWORKS_SETTING))
    ca_file = (environ.get(CA_SETTING) or "").strip()
    if ca_file and not ca_file.startswith("/"):
        raise GitHostError(TEXT_CA_PATH)
    if (networks or ca_file) and not found.server:
        raise GitHostError(TEXT_PUBLIC_HOST)
    return GitHost(
        host=found.host,
        api_host=found.api_host,
        api_prefix=found.api_prefix,
        networks=networks,
        ca_file=ca_file,
    )


def read_ca(host: GitHost) -> GitHost:
    """The host with its CA file's certificates (PEM, read whole up to 1 MiB), checked by TLS
    itself; the same host when it names no file. Raises ``GitHostError``."""
    if not host.ca_file:
        return host
    try:
        with open(host.ca_file, "rb") as handle:
            data = handle.read(MAX_CA_BYTES + 1)
    except OSError:
        raise GitHostError(TEXT_CA) from None
    try:
        if len(data) > MAX_CA_BYTES or b"-----BEGIN CERTIFICATE-----" not in data:
            raise ValueError
        ssl.create_default_context(cadata=data.decode("ascii"))
    except (ValueError, ssl.SSLError):
        raise GitHostError(TEXT_CA) from None
    return GitHost(
        host=host.host,
        api_host=host.api_host,
        api_prefix=host.api_prefix,
        networks=host.networks,
        ca_file=host.ca_file,
        ca=data,
    )
