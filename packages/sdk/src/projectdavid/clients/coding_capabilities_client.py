"""What the deployment offers the caller for coding sessions (spec 016, task T085).

A form that lets someone set up a coding agent should offer what works: network for the
session, a credential for a host, git, explorers, and the limits that a session and a workspace
have are the operator's to switch and set, and one owner may have them while another does not.
This client reads them in one call. The answer is about the owner of the key alone, holds no
secret, and says ``available: false`` when the deployment has no sandbox for coding sessions.
"""

from __future__ import annotations

from typing import Any, Dict

from projectdavid.clients.base_client import BaseAPIClient

#: The route of the caller's capabilities.
CAPABILITIES_PATH = "/v1/coding/capabilities"


class CodingCapabilitiesClient(BaseAPIClient):
    """``client.coding_capabilities``: what the operator allows the owner of the key."""

    def retrieve(self) -> Dict[str, Any]:
        """The capabilities of the caller, as Core answers them.

        ``available`` (a sandbox is configured), ``modes``, ``environments``, ``network``
        (``enabled``, ``max_hosts`` and ``credentials`` with ``enabled``, ``max``, ``used`` and
        ``per_agent``), ``git`` (``enabled``, ``host`` and ``install_url``, the address where the
        owner installs the operator's GitHub App, when the host is github.com), ``explorers``
        and ``limits`` (sessions and workspaces, bytes, retention, lifetime and approval seconds).
        Every field is always present: a client never has to guess.
        """
        response = self.client.get(CAPABILITIES_PATH)
        response.raise_for_status()
        return response.json()
