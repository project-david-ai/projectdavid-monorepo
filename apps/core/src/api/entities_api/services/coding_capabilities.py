"""What a deployment offers one owner for coding sessions (spec 016 tasks T085; contracts/
capabilities.md).

``GET /v1/coding/capabilities`` tells a caller, from the operator's settings as they are now, which
parts of the coding tool a declaration of theirs may use and within which limits, so that a
client's forms offer what works and not what Core would refuse. Nothing is decided here that a
rule elsewhere does not decide: each answer is the result of the function that the declaration's
rules and the session's admission call (``egress.policy.owner_permitted``, its credentials
setting, ``coding_git.owner_permitted``, ``coding_explore.explorers``), so an answer never says yes
where a declaration would be refused (INV-COD-32). The limits are read by the names, and with the
defaults, that the sandbox service reads them; a drift between the two is a failure of the
invariant's test, which compares them with the sandbox's own.

The answer holds counts, numbers, names of switches and one address of the operator's GitHub App.
It holds no secret, no list of another owner and no host of the operator's private origins.
"""

from __future__ import annotations

import os
from typing import Any, Mapping, Optional

from src.api.entities_api.egress import credentials as wire_rules
from src.api.entities_api.egress import policy as egress_policy
from src.api.entities_api.services import (
    coding_approval,
    coding_credentials,
    coding_explore,
    coding_git,
    coding_tool,
    coding_workspaces,
)

#: The sandbox service's defaults (``sandbox.services.coding.settings.DEFAULTS``), read there by
#: the names below; the invariant compares these with them.
DEFAULT_SESSIONS_PER_OWNER = 2
DEFAULT_SESSIONS_TOTAL = 8
DEFAULT_WORKSPACES_PER_OWNER = 10
DEFAULT_RETENTION_SECONDS = 72 * 3600
DEFAULT_LIFETIME_SECONDS = 14_400

#: The one git host whose install address is given: GitHub's own. Another host's address of the
#: app depends on its kind, and the operator tells their owners where it is.
GITHUB_COM = "github.com"


def _positive(name: str, default: int, environ: Mapping[str, str]) -> int:
    """A setting as the sandbox reads it: a positive whole number, else the default. A value that
    is neither blank nor a positive whole number is no limit in force, as the sandbox service
    refuses to start with it and names the setting, so the answer shows the default."""
    raw = (environ.get(name) or "").strip()
    if raw.isdecimal() and int(raw) > 0:
        return int(raw)
    return default


def install_url(config: coding_git.GitConfig) -> Optional[str]:
    """Where an owner installs the operator's GitHub App on their repositories: the app's page
    on github.com, and nothing for any other git host."""
    app = config.app
    if app is None or config.host.host != GITHUB_COM or not app.slug:
        return None
    return f"https://{GITHUB_COM}/apps/{app.slug}/installations/new"


def capabilities(
    db: Any, owner_id: str, environ: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """The caller's answer: every field is always present, so a client never guesses."""
    environ = os.environ if environ is None else environ
    egress = egress_policy.egress_config(environ)
    network_on = egress_policy.owner_permitted(egress, owner_id)
    credentials_on = network_on and egress.credentials > 0
    git = coding_git.git_config(environ)
    git_on = coding_git.owner_permitted(git, owner_id)
    explorers = coding_explore.explorers(environ)
    return {
        "available": coding_workspaces.configured(environ),
        "modes": list(coding_tool.MODES),
        "environments": sorted(coding_tool.environment_names(environ)),
        "network": {
            "enabled": network_on,
            "max_hosts": egress.max_owner_hosts if network_on else 0,
            "credentials": {
                "enabled": credentials_on,
                "max": egress.credentials if credentials_on else 0,
                "used": coding_credentials.stored_count(db, owner_id),
                "per_agent": wire_rules.MAX_DECLARED if credentials_on else 0,
            },
        },
        "git": {
            "enabled": git_on,
            "host": git.host.host if git_on else None,
            "install_url": install_url(git) if git_on else None,
        },
        "explorers": {
            "enabled": explorers > 0,
            "max": explorers,
            "seconds": coding_explore.explorer_seconds(environ),
        },
        "limits": {
            "sessions_per_owner": _positive(
                "CODING_SESSIONS_PER_OWNER", DEFAULT_SESSIONS_PER_OWNER, environ
            ),
            "sessions_total": _positive(
                "CODING_SESSIONS_TOTAL", DEFAULT_SESSIONS_TOTAL, environ
            ),
            "workspaces_per_owner": _positive(
                "CODING_WORKSPACES_PER_OWNER", DEFAULT_WORKSPACES_PER_OWNER, environ
            ),
            "workspace_bytes": coding_workspaces.workspace_limit(environ),
            "retention_seconds": _positive(
                "CODING_WORKSPACE_RETENTION_SECONDS", DEFAULT_RETENTION_SECONDS, environ
            ),
            "lifetime_seconds": _positive(
                "CODING_SESSION_LIFETIME_SECONDS", DEFAULT_LIFETIME_SECONDS, environ
            ),
            "approval_seconds": coding_approval.approval_seconds(environ),
        },
    }
