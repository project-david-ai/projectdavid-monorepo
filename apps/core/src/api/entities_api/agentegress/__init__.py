"""The agent egress plane (spec 017, contracts/agent-egress.md).

Every connection of Core whose destination a tenant or a model chooses (MCP calls and discovery,
web reads and every request of a page, favicons) leaves the platform through this plane, and so
does every request of the metasearch service to its engines. The plane runs Core's API image with
an entry point of its own (``python -m src.api.entities_api.agentegress``), on a network that no
other service joins, and serves only on two Unix sockets: Core's (``core.sock``) and SearxNG's
relay's (``search.sock``). It forwards tunnels only: it reads nothing inside one, terminates no
TLS and holds no credential.

It imports the outbound planes' shared core (``outbound``), principle VI's policy module and
``h11``, and nothing of another plane (INV-ARC-04).
"""
