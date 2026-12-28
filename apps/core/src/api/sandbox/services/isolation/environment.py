"""The environment that untrusted code is allowed to inherit."""

from __future__ import annotations

from typing import Mapping

# Names the service may hand to generated code. Everything else, in particular
# SANDBOX_SERVICE_KEY, ADMIN_API_KEY, SANDBOX_AUTH_SECRET and any upload capability, is dropped.
CHILD_ENV_ALLOWLIST = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "PYTHONPATH",
        "MPLCONFIGDIR",
        "LD_LIBRARY_PATH",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "TMPDIR",
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
    }
)


def build_child_env(environ: Mapping[str, str]) -> dict[str, str]:
    """Filter ``environ`` down to the allowlist, plus ``LC_*`` locale names."""
    return {
        key: value
        for key, value in environ.items()
        if key in CHILD_ENV_ALLOWLIST or key.startswith("LC_")
    }
