"""The shared core of the platform's outbound planes (spec 017, contracts/shared-core.md).

The coding sessions' egress proxy (``egress``), their git proxy (``gitproxy``) and the agent
egress plane (``agentegress``) each run as a service of their own, with their own network,
volumes, settings and credentials. What they share lives here, and they import nothing from one
another (INV-ARC-04): the second wall and the privilege drop (``wall.py``), the operator's private
networks (``private.py``), exact host names and host lists (``hosts.py``), principle VI's
destinations and the upstream TLS context (``destinations.py``), and the record line and what it
may show (``record.py``). This package imports no plane.
"""
