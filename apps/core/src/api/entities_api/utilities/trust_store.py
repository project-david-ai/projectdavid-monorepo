"""The certificate authorities that this process trusts, read once.

httpx reads the whole bundle again for every client that is made without a context of its own.
That takes 30 to 50 milliseconds of a processor on the event loop, which serves nobody else
meanwhile, and a coding Run made three such clients for each of its model's calls: to have it
admitted, to have it settled, and to run the command that it asked for.

The context is the one that httpx would have made for each of these clients: the same bundle, and
no setting of the environment is followed (``trust_env=False``), as they have it themselves.
"""

from __future__ import annotations

import ssl
from functools import lru_cache

import httpx


@lru_cache(maxsize=1)
def trust_store() -> ssl.SSLContext:
    """The context for a client that lives for one call: ``httpx.AsyncClient(verify=...)``."""
    return httpx.create_ssl_context(trust_env=False)
