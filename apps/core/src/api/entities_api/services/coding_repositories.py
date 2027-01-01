"""What an owner can start a workspace from: the repositories and branches that their linked GitHub
account reaches through the operator's app (spec 016, FR-121; contracts/git-push.md, section 12).

A client shows them as lists, so that nobody has to type a name. The answer is GitHub's of that
moment, and the workspace's own checks decide again when one is chosen (INV-COD-22). Nothing of it
is stored, or logged, where the HTTP library would name each repository that is looked at. What an
owner may see (INV-COD-61):

- of the linked account's own installation of the app, every repository, once GitHub names the
  account by its id;
- of another account's, an organisation's or a person's, a repository that the linked account can
  write to, and a private one that it can read. Another account of which nothing may be shown reads
  like one that has no installation, and so does a repository that the linked account cannot read:
  once GitHub has said that the app is there, no failure tells it either.

GitHub is asked with tokens that this module's calls mint and revoke before the answer: one that
reads an installation's metadata and nothing else, and one for a repository's branches. Each list
is bounded in its pages, its checks and its time, and says when it is not whole. The requests of a
list count at GitHub for the operator's one app and for the installation that they look at, which
can be a stranger's: the router counts an owner's lists first, and lists leave half of each hour to
clones, pushes and pull requests (``GitHubApp.spares``). The organisations of an account without an
installation of its own are asked for without a token, of which GitHub answers few; this process
keeps them for some minutes.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from src.api.entities_api.services import coding_git
from src.api.entities_api.services.coding_git import GitFailure
from src.api.entities_api.services.github_app import (
    READ_LEVELS,
    WRITE_LEVELS,
    GitHubApp,
    GitHubUnavailable,
    ListedRepository,
    NotAvailable,
)
from src.api.entities_api.utilities.content_free_log import content_free

#: The pages of one installation (50 repositories each) and of one repository's branches (100).
MAX_REPOSITORY_PAGES = 6
MAX_BRANCH_PAGES = 5
#: Another account's repositories whose access is asked for one by one, those pushed to last first.
MAX_CHECKS = 100
CHECKS_AT_ONCE = 8
#: The organisations of the linked account that are looked at without being named.
MAX_ORGANIZATIONS = 10
#: After this time a list ends with what it has.
LIST_SECONDS = 20.0
#: The lists that one owner may ask for in a minute.
LISTS_PER_MINUTE = 30
TEXT_TOO_MANY = "Too many lists were asked for. Wait a minute."
#: One answer for a repository that is not there, that the app or the account cannot reach, and
#: that cannot be looked at for the moment.
TEXT_BRANCHES = (
    "The repository is not available: install the app on it and check that your linked "
    "account can read it, or ask for its branches again later."
)
#: GitHub answers a server 60 requests without a token in an hour: for so many seconds the
#: organisations that it named for an account are not asked for again.
ORGANIZATIONS_SECONDS = 600.0
_ORGANIZATIONS: dict[tuple[str, int], tuple[float, list[str]]] = {}

_ACCOUNT = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")


def _linked(
    db: Any, owner_id: str, client: Optional[GitHubApp]
) -> tuple[coding_git.GitConfig, str, int, GitHubApp]:
    """The settings, the linked account and a client, with the database's connection given back:
    nothing holds it while GitHub answers."""
    config = coding_git.require_enabled(owner_id)
    assert config.app is not None
    link = coding_git.link_of(db, owner_id, config.host.host)
    if link is None:
        raise GitFailure(409, coding_git.TEXT_LINK_FIRST)
    login, account_id = link.login, int(link.account_id)
    db.rollback()
    return config, login, account_id, client or GitHubApp(config.app)


def _named(listed: ListedRepository, host: str) -> bool:
    """Whether a workspace can be made from it: its name and default branch are ones that Core
    takes, and it is not archived, where nothing can be pushed."""
    return (
        not listed.archived
        and coding_git.parse_repository(f"{host}/{listed.repository.full_name}")
        is not None
        and coding_git.valid_ref_name(
            listed.repository.default_branch, coding_git.MAX_REF_CHARS
        )
    )


def _last_pushed_first(listed: ListedRepository) -> tuple[float, str]:
    return (-(listed.pushed_at or 0.0), listed.repository.full_name.lower())


class _Survey:
    """One request's look at the installations that the linked account reaches."""

    def __init__(
        self,
        client: GitHubApp,
        host: str,
        login: str,
        account_id: int,
        clock: Callable[[], float],
    ):
        self.client = client
        self.host = host
        self.login = login
        self.account_id = account_id
        self.clock = clock
        self.ends_at = clock() + LIST_SECONDS
        self.accounts: list[str] = []
        self.found: list[tuple[ListedRepository, bool]] = []
        self.complete = True

    def late(self) -> bool:
        return self.clock() >= self.ends_at

    def _listed(self, token: str) -> tuple[list[ListedRepository], bool]:
        rows, whole = self.client.installation_repositories(
            token, pages=MAX_REPOSITORY_PAGES
        )
        usable = [row for row in rows if _named(row, self.host)]
        return sorted(usable, key=_last_pushed_first), whole

    def _organizations(self, token: Optional[str]) -> list[str]:
        """The organisations that the linked account shows itself a member of."""
        now, asked = self.clock(), (self.host, self.account_id)
        if token is None:
            for other, (until, names) in list(_ORGANIZATIONS.items()):
                if until <= now:
                    _ORGANIZATIONS.pop(other, None)
                elif other == asked:
                    return names
        try:
            names = self.client.organizations(self.login, token, most=MAX_ORGANIZATIONS)
        except GitHubUnavailable:
            self.complete = False
            return []
        names = [name for name in names if _ACCOUNT.fullmatch(name)]
        if token is None:
            _ORGANIZATIONS[asked] = (now + ORGANIZATIONS_SECONDS, names)
        return names

    def own(self, *, organizations: bool) -> list[str]:
        """The linked account's own installation; the answer names its ``organizations``, where
        they are wanted: the app may be on one of them, and not on the account."""
        try:
            installation = self.client.account_installation(
                self.login, account_id=self.account_id
            )
            with self.client.surveying(installation) as token:
                rows, whole = self._listed(token)
                names = self._organizations(token) if organizations else []
        except NotAvailable:
            return self._organizations(None) if organizations else []
        self.complete = self.complete and whole
        self.accounts.append(self.login)
        self.found.extend((row, True) for row in rows)
        return names

    def other(self, account: str) -> None:
        """Another account's installation: only what the linked account can work with there. That
        there is more is said beside something that is shown, or else the answer would tell an
        account with the app from one without it. That a part could not be read is said always.
        """
        installation = self.client.account_installation(account)

        def level(row: ListedRepository) -> Optional[str]:
            if self.late() or not self.client.spares(installation):
                return None
            with content_free():  # a thread of the pool does not take it over
                try:
                    return self.client.permission(
                        row.repository.full_name, self.account_id, self.login, token
                    )
                except GitHubUnavailable:
                    return None

        try:
            with self.client.surveying(installation) as token:
                rows, whole = self._listed(token)
                if len(rows) > MAX_CHECKS:
                    rows, whole = rows[:MAX_CHECKS], False
                with ThreadPoolExecutor(max_workers=CHECKS_AT_ONCE) as pool:
                    levels = list(pool.map(level, rows))
        except GitHubUnavailable:
            self.complete = False
            return
        shown = []
        for row, permission in zip(rows, levels):
            if permission is None:
                whole = False
            elif permission in WRITE_LEVELS:
                shown.append((row, True))
            elif permission in READ_LEVELS and row.repository.private:
                shown.append((row, False))
        if shown:
            self.accounts.append(account)
            self.found.extend(shown)
            self.complete = self.complete and whole
        elif None in levels:
            self.complete = False


@content_free()
def repositories(
    db: Any,
    owner_id: str,
    account: Optional[str] = None,
    *,
    client: Optional[GitHubApp] = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """The repositories that the owner can start a workspace from, the last pushed to first: of
    the linked account and of the organisations it shows, or of the one ``account`` named.
    """
    if account is not None and not _ACCOUNT.fullmatch(account):
        raise GitFailure(422, coding_git.TEXT_INVALID)
    config, login, account_id, client = _linked(db, owner_id, client)
    host = config.host.host
    survey = _Survey(client, host, login, account_id, clock)
    others = [account] if account is not None else []
    if account is None or account.lower() == login.lower():
        try:
            others = survey.own(organizations=account is None)
        except GitHubUnavailable:
            raise GitFailure(503, coding_git.TEXT_UNAVAILABLE) from None
    for name in others:
        if survey.late():
            survey.complete = False
            break
        try:
            survey.other(name)
        except NotAvailable:
            continue
        except GitHubUnavailable:
            if account is not None:
                raise GitFailure(503, coding_git.TEXT_UNAVAILABLE) from None
            survey.complete = False
    if account is not None and others and not survey.found:
        # One answer for an account without the app, for one where the linked account can work with
        # nothing, and for one that could not be read: Core does not say which it is.
        survey.complete = False
    survey.found.sort(key=lambda entry: _last_pushed_first(entry[0]))
    return {
        "host": host,
        "accounts": survey.accounts,
        "repositories": [
            {
                "repository": f"{host}/{row.repository.full_name}",
                "private": row.repository.private,
                "default_branch": row.repository.default_branch,
                "can_push": can_push,
                "pushed_at": (
                    coding_git.iso(row.pushed_at) if row.pushed_at is not None else None
                ),
            }
            for row, can_push in survey.found
        ],
        "complete": survey.complete,
    }


@content_free()
def branches(
    db: Any,
    owner_id: str,
    repository: str,
    *,
    client: Optional[GitHubApp] = None,
) -> dict[str, Any]:
    """The branches that a workspace can start from, the repository's default branch first, after
    the same checks as a clone's (INV-COD-22)."""
    config, login, account_id, client = _linked(db, owner_id, client)
    host = config.host.host
    parsed = coding_git.parse_repository(f"{host}/{repository}")
    if parsed is None:
        raise GitFailure(422, coding_git.TEXT_INVALID)
    full_name = f"{parsed[1]}/{parsed[2]}"
    try:
        installation = client.installation_id(full_name)
    except NotAvailable:
        raise GitFailure(422, TEXT_BRANCHES) from None
    except GitHubUnavailable:
        raise GitFailure(503, coding_git.TEXT_UNAVAILABLE) from None
    try:
        if not client.spares(installation):
            raise GitHubUnavailable("limit")
        access = client.access(
            installation, login, account_id=account_id, full_name=full_name
        )
        if not access.allows(coding_git.FETCH):
            raise NotAvailable()
        token = client.mint(
            installation, {"contents": "read"}, repository_id=access.repository.id
        )
        try:
            names, complete = client.branches(
                access.repository.full_name, token.token, pages=MAX_BRANCH_PAGES
            )
        finally:
            client.revoke(token.token)
    except (NotAvailable, GitHubUnavailable):
        # The app is on the repository: who cannot read it is not told that by another answer.
        raise GitFailure(422, TEXT_BRANCHES) from None
    default = access.repository.default_branch
    others = sorted(
        {
            name
            for name in names
            if name != default
            and coding_git.valid_ref_name(name, coding_git.MAX_REF_CHARS)
        },
        key=lambda name: (name.lower(), name),
    )
    return {
        "repository": f"{host}/{access.repository.full_name}",
        "default_branch": default,
        "branches": [default, *others],
        "branch_prefix": config.branch_prefix,
        "complete": complete,
    }
