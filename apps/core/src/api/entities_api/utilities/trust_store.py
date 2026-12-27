"""The certificate authorities that this process trusts, read once.

httpx reads the whole bundle again for every client that is made without a context of its own.
That takes 30 to 50 milliseconds of a processor on the event loop, which serves nobody else
meanwhile, and a coding Run made three such clients for each of its model's calls: to have it
admitted, to have it settled, and to run the command that it asked for.

The context is the one that httpx would have made for each of these clients: the same bundle, and
no setting of the environment is followed (``trust_env=False``), as they have it themselves.

Operator billing bridges may additionally trust an explicit CA PEM file specified via
``INTERNAL_TLS_CA_FILE`` (for example a private or local-development CA). That file is loaded on
top of the default public trust bundle with ``CERT_REQUIRED`` and ``check_hostname=True`` kept
enabled, and invalid paths fail closed.
"""

from __future__ import annotations

import os
import ssl
from functools import lru_cache
from pathlib import Path

import httpx

INTERNAL_TLS_CA_ENV = "INTERNAL_TLS_CA_FILE"


@lru_cache(maxsize=1)
def trust_store() -> ssl.SSLContext:
    """The context for a client that lives for one call: ``httpx.AsyncClient(verify=...)``."""
    return httpx.create_ssl_context(trust_env=False)


@lru_cache(maxsize=4)
def _internal_trust_store_cached(
    ca_path: str, mtime_ns: int, size: int
) -> ssl.SSLContext:
    _ = (mtime_ns, size)
    ctx = httpx.create_ssl_context(trust_env=False)
    ctx.load_verify_locations(cafile=ca_path)
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True
    return ctx


def internal_trust_store() -> ssl.SSLContext:
    """SSL context for operator-owned internal bridges.

    Uses public roots when ``INTERNAL_TLS_CA_FILE`` is unset. When set, requires an absolute
    path to a readable, non-empty PEM CA file and fails closed otherwise. Verification and
    hostname checking are never disabled.
    """
    raw = os.getenv(INTERNAL_TLS_CA_ENV, "").strip()
    if not raw:
        return trust_store()
    path = Path(raw)
    if not path.is_absolute() or not path.is_file():
        raise ValueError(f"{INTERNAL_TLS_CA_ENV} must be an absolute path to a file.")
    stat_result = path.stat()
    if stat_result.st_size <= 0:
        raise ValueError(f"{INTERNAL_TLS_CA_ENV} file is empty.")
    try:
        return _internal_trust_store_cached(
            str(path), stat_result.st_mtime_ns, stat_result.st_size
        )
    except (OSError, ssl.SSLError) as exc:
        raise ValueError(
            f"{INTERNAL_TLS_CA_ENV} is not a valid PEM CA bundle."
        ) from exc
