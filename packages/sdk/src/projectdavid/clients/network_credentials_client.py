"""The owner's network credentials, for coding sessions (spec 016, task T047).

A coding session reaches the hosts of its allow-list through the platform's egress proxy, which
can add the owner's own credential to the requests for one host (a private registry, a private
repository's host) so that the session itself never holds it. The owner stores the secret here,
once, for one exact host; a Run whose declaration names the host in ``credentials`` has the proxy
add it to that host's requests, and nowhere else. This client stores, reads, lists and deletes
what the owner stored; the secret is sent once and never comes back: what is read is the host, the
kind of credential, the username or the header's name, and the times, never a value.

Three kinds, each one request header: ``bearer`` (``Authorization: Bearer <value>``), ``basic``
(``Authorization: Basic`` of ``<username>:<value>``) and ``header`` (a header of the owner's naming
with ``<value>``). Only the owner's own key reaches the owner's credentials, and a key made
read-only can list and read but not store or delete.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from projectdavid.clients.base_client import BaseAPIClient

#: The routes of the owner's credentials.
CREDENTIALS_PATH = "/v1/coding/network-credentials"
#: Core's answer for a host that has none.
CREDENTIAL_MISSING = "Network credential not found"
#: The kinds that Core accepts.
KINDS = ("bearer", "basic", "header")


class NetworkCredentialsClient(BaseAPIClient):
    """``client.network_credentials``: the owner's credentials for hosts of coding sessions."""

    def put_credential(
        self,
        host: str,
        *,
        kind: str,
        value: str,
        username: Optional[str] = None,
        header: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Store the credential for ``host``, replacing the one that is there.

        ``kind`` is ``bearer`` (a token, ``value``), ``basic`` (``username`` and ``value``) or
        ``header`` (the header's name in ``header``, its value in ``value``). The answer says
        what was stored without its value; the secret is sent only here.
        """
        if not isinstance(host, str) or not host:
            raise ValueError("host must be the exact name of the host.")
        if kind not in KINDS:
            raise ValueError("kind must be one of: " + ", ".join(KINDS) + ".")
        if not isinstance(value, str) or not value:
            raise ValueError("value must be the secret, as text.")
        body: Dict[str, Any] = {"kind": kind, "value": value}
        if username is not None:
            body["username"] = username
        if header is not None:
            body["header"] = header
        response = self.client.put(_path(host), json=body)
        response.raise_for_status()
        return response.json()

    def retrieve_credential(self, host: str) -> Optional[Dict[str, Any]]:
        """What the owner stored for ``host`` (never its value), or ``None`` when nothing is."""
        response = self.client.get(_path(host))
        if response.status_code == 404 and _detail(response) == CREDENTIAL_MISSING:
            return None
        response.raise_for_status()
        return response.json()

    def list_credentials(self) -> List[Dict[str, Any]]:
        """Everything the owner stored, oldest first, without any value."""
        response = self.client.get(CREDENTIALS_PATH)
        response.raise_for_status()
        return response.json()

    def delete_credential(self, host: str) -> bool:
        """Remove the credential for ``host``: the sessions that hold it drop it at once.

        ``True`` when there was one, ``False`` when there was none.
        """
        response = self.client.delete(_path(host))
        if response.status_code == 404 and _detail(response) == CREDENTIAL_MISSING:
            return False
        response.raise_for_status()
        return True


def _path(host: str) -> str:
    if not isinstance(host, str) or not host:
        raise ValueError("host must be the exact name of the host.")
    # Whatever the text holds, it is one segment of the path.
    return f"{CREDENTIALS_PATH}/{quote(host, safe='')}"


def _detail(response: httpx.Response) -> Optional[str]:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("detail") if isinstance(body, dict) else None
