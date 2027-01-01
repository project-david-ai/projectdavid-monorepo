"""The owner's link to a GitHub account and the repositories it reaches, for git in coding sessions
(spec 016, phase 2c).

A coding session pushes to its workspace's repository through the platform's git proxy, which adds
a token of the operator's GitHub App that the session never sees. Before a workspace can be cloned
from a repository, its owner links a GitHub account once, by GitHub's own sign-in: this client
starts the sign-in (the address to open in a browser), completes it with the code and the state
that the client's own callback page received, reads the link and deletes it. The link holds the
account's id and login, never a token; deleting it ends git for the owner's sessions at once.
Only the owner's own key reaches the owner's link.

Once an account is linked, the client lists the repositories that a workspace can be made from and
the branches of one of them (tasks T256), so that an application can offer them to choose from.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

import httpx

from projectdavid.clients.base_client import BaseAPIClient

#: The link routes of the one host that phase 2c serves.
GITHUB_LINK_PATH = "/v1/git/links/github"
#: Core's answer for an owner who has no link.
LINK_MISSING = "Git account link not found"
#: The lists of what the linked account reaches.
REPOSITORIES_PATH = "/v1/git/repositories"
#: Completing a sign-in asks GitHub for a token and for the account; it may take a moment.
LINK_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
#: ``<owner>/<name>``, with or without the host before it, as the lists name a repository.
REPOSITORY_NAME = re.compile(r"(?:[A-Za-z0-9.-]+/)?([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)")


class GitClient(BaseAPIClient):
    """``client.git``: the owner's linked GitHub account and what it reaches."""

    def start_github_link(self) -> Dict[str, Any]:
        """GitHub's sign-in address for the operator's app, and when it expires.

        Open ``authorize_url`` in a browser. GitHub sends the browser back to the address that the
        operator registered for the app, with a ``code`` and a ``state``: pass both to
        :meth:`complete_github_link` with the same key, before ``expires_at``.
        """
        response = self.client.post(GITHUB_LINK_PATH, timeout=LINK_TIMEOUT)
        response.raise_for_status()
        return response.json()

    def complete_github_link(self, code: str, state: str) -> Dict[str, Any]:
        """Complete the sign-in that this owner started; the link (host, account id, login)."""
        if not isinstance(code, str) or not code:
            raise ValueError("code must be the code that GitHub returned.")
        if not isinstance(state, str) or not state:
            raise ValueError("state must be the state that GitHub returned.")
        response = self.client.post(
            f"{GITHUB_LINK_PATH}/complete",
            json={"code": code, "state": state},
            timeout=LINK_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    def retrieve_github_link(self) -> Optional[Dict[str, Any]]:
        """The owner's link, or ``None`` when there is none."""
        response = self.client.get(GITHUB_LINK_PATH)
        if response.status_code == 404 and _detail(response) == LINK_MISSING:
            return None
        response.raise_for_status()
        return response.json()

    def delete_github_link(self) -> None:
        """Remove the owner's link; the git access of their sessions ends at once."""
        response = self.client.delete(GITHUB_LINK_PATH, timeout=LINK_TIMEOUT)
        response.raise_for_status()
        return None

    def list_repositories(self, account: Optional[str] = None) -> Dict[str, Any]:
        """The repositories that the owner can make a workspace from, the last pushed to first.

        Without ``account``, those of the linked account and of the organisations that it shows
        itself a member of; with it, those of that one person or organisation. In each case only
        where the operator's app is installed. The answer holds ``host``, ``accounts``,
        ``repositories`` (each with ``repository``, ``private``, ``default_branch``, ``can_push``
        and ``pushed_at``) and ``complete``, which is false when there are more than it lists, a
        part could not be read, or nothing of the ``account`` is listed.
        """
        response = self.client.get(
            REPOSITORIES_PATH,
            params=None if account is None else {"account": account},
            timeout=LINK_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    def list_branches(self, repository: str) -> Dict[str, Any]:
        """The branches of ``repository`` (``<owner>/<name>``, or as a list names it), which the
        linked account can read: ``default_branch``, ``branches`` (the default one first),
        ``branch_prefix``, which begins the name of every session's own branch, and ``complete``.
        """
        named = REPOSITORY_NAME.fullmatch(repository)
        if named is None or named[2] in (".", ".."):
            raise ValueError("repository must be <owner>/<name>, as a list names it.")
        response = self.client.get(
            f"{REPOSITORIES_PATH}/{named[1]}/{named[2]}/branches", timeout=LINK_TIMEOUT
        )
        response.raise_for_status()
        return response.json()


def _detail(response: httpx.Response) -> Optional[str]:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("detail") if isinstance(body, dict) else None
