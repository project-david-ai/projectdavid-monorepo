"""Core's client of the operator's GitHub App (spec 016 phase 2c; contracts/git-push.md, 2 and 6).

The operator registers one GitHub App for the deployment, with the repository permissions Contents
(read and write) and Metadata (read), and Pull requests (read and write) when owners may open pull
requests from their workspaces' branches (tasks T074), and nothing else. Its private key and its
client secret are files that only Core's API reads: the key signs the app's short-lived JSON Web
Tokens and never leaves this process (INV-COD-23). This module:

- finds a repository's installation of the app, with the app's JSON Web Token;
- checks an account's access to a repository with a token narrowed to that repository and to
  ``metadata`` (read), revoked at once;
- mints the installation token of a session or of a clone, narrowed to one repository and to
  ``contents`` read or write, and revokes tokens;
- completes an owner's sign-in: the code's exchange with the state's PKCE verifier, the account's
  id and login, and the user token's deletion;
- lists an installation's repositories with a token that reads the metadata of that installation
  and nothing else, and a repository's branches with a token narrowed to it (INV-COD-61);
- finds and opens a pull request from a workspace's branch, with a token narrowed to that
  repository, to ``pull_requests`` (write) and to ``contents`` (read), without which GitHub
  opens none in a private repository, that its caller revokes (INV-COD-25).

Every call goes to the operator's git host (``gitproxy/host.py``, tasks T072: github.com, a GHE.com
subdomain or a GitHub Enterprise Server), to its REST API or its sign-in, over HTTPS verified
against the public roots and, for a server that has one, the operator's CA; without the
deployment's proxy settings; and follows no redirect to another host or out of the REST API. No
token is stored or logged: a failure is logged by its kind, never with a header, a body or a
token.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import ssl
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Mapping, Optional, Union
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

from src.api.entities_api.gitproxy.host import GITHUB_COM, GitHost

log = logging.getLogger(__name__)

API_VERSION = "2022-11-28"
USER_AGENT = "projectdavid-coding-git"
#: The app's JSON Web Token lives 9 minutes, under GitHub's limit of 10, issued a minute early
#: for clock drift (GitHub's own advice).
JWT_SECONDS = 540
JWT_SKEW_SECONDS = 60
MAX_REDIRECTS = 3
MAX_ANSWER_BYTES = 1024 * 1024
TIMEOUT = httpx.Timeout(20, connect=5)
#: The permissions of an account, as GitHub names their base levels.
READ_LEVELS = frozenset({"read", "write", "admin"})
WRITE_LEVELS = frozenset({"write", "admin"})
#: GitHub describes each repository of a list in some 6 KB, and a branch in a few hundred bytes.
REPOSITORIES_PER_PAGE = 50
BRANCHES_PER_PAGE = 100
#: The app itself, where its installations go by their ids.
THE_APP = 0
#: Whose requests of this hour are more than half gone (the app's, or those with the tokens of one
#: installation), and when GitHub counts anew. Each process learns it from GitHub's answers.
_HALF_GONE: dict[int, float] = {}


def verified(host: GitHost) -> Union[ssl.SSLContext, bool]:
    """TLS to the git host: the public roots, and for a server whose CA the operator gave, those
    roots and that CA, for this host only (INV-COD-26)."""
    if not host.ca:
        return True
    import certifi

    context = ssl.create_default_context(cafile=certifi.where())
    context.load_verify_locations(cadata=host.ca.decode("ascii"))
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


class GitHubUnavailable(Exception):
    """GitHub could not be reached, refused the app, or answered something unexpected."""


class NotAvailable(Exception):
    """The repository does not exist, the app is not installed on it, or the account cannot
    reach it. One exception for all three, so that a caller cannot tell them apart."""


class SignInFailed(Exception):
    """GitHub refused the sign-in's code, for whatever reason."""


class PullRequestRefused(Exception):
    """GitHub refused to open a pull request. ``kind`` says why, from the fields of GitHub's
    answer, never its words: ``head`` (the branch is not on GitHub), ``base`` (no such base
    branch), ``commits`` (nothing to merge), ``exists`` (one is open already) or ``other``.
    """

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True)
class App:
    """The operator's app: its id, its client id, its slug, the two secrets' contents, and the
    git host where the operator registered it (INV-COD-26)."""

    app_id: str
    client_id: str
    slug: str
    private_key: str = field(repr=False)
    client_secret: str = field(repr=False)
    host: GitHost = GITHUB_COM


@dataclass(frozen=True)
class Repository:
    id: int
    full_name: str
    private: bool
    default_branch: str


@dataclass(frozen=True)
class ListedRepository:
    """A repository of an installation as a list names it, and when it was last pushed to."""

    repository: Repository
    archived: bool
    pushed_at: Optional[float]


@dataclass(frozen=True)
class InstallationToken:
    """A token of the app's installation, narrowed to one repository; never stored."""

    token: str = field(repr=False)
    expires_at: float
    #: The repository's current full name, as the token's answer gives it (a rename or a
    #: transfer changes it; the id does not).
    full_name: str


@dataclass(frozen=True)
class PullRequest:
    """An open pull request of a repository, as Core answers it: its number and its address on
    GitHub, its branch, the branch it goes into, and whether it is a draft."""

    number: int
    url: str
    head: str
    base: str
    draft: bool


@dataclass(frozen=True)
class Access:
    """What a check found: the repository and the account's base permission on it."""

    repository: Repository
    permission: str

    def allows(self, level: str) -> bool:
        """``push`` needs write; ``fetch`` (and a clone) needs read, or a public repository."""
        if level == "push":
            return self.permission in WRITE_LEVELS
        return self.permission in READ_LEVELS or not self.repository.private


def _too_many(response: httpx.Response) -> bool:
    """Whether GitHub refuses because too much was asked, in the hour or at once. It says so with
    403 as well as with 429, and a 403 is otherwise its answer about a right."""
    if response.status_code != 403:
        return response.status_code == 429
    headers = response.headers
    return (
        headers.get("x-ratelimit-remaining") == "0"
        or "retry-after" in headers
        or "rate limit" in response.text.lower()
    )


def pkce_challenge(verifier: str) -> str:
    """RFC 7636's ``S256`` challenge of a verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _refusal_kind(response: httpx.Response) -> str:
    """Why GitHub refused a pull request (``PullRequestRefused``), from its answer's errors."""
    try:
        answer = response.json()
    except ValueError:
        return "other"
    errors = answer.get("errors") if isinstance(answer, dict) else None
    for error in errors if isinstance(errors, list) else ():
        if not isinstance(error, dict):
            continue
        if error.get("code") == "invalid" and error.get("field") in ("head", "base"):
            return str(error["field"])
        message = error.get("message")
        if isinstance(message, str) and message.startswith("No commits between"):
            return "commits"
        if isinstance(message, str) and message.startswith(
            "A pull request already exists"
        ):
            return "exists"
    return "other"


def _repository(answer: Any) -> Optional[Repository]:
    """A repository as GitHub describes it, or None when the description is not whole."""
    if not isinstance(answer, dict):
        return None
    repository_id, name = answer.get("id"), answer.get("full_name")
    private, default_branch = answer.get("private"), answer.get("default_branch")
    if (
        isinstance(repository_id, bool)
        or not isinstance(repository_id, int)
        or repository_id <= 0
        or not isinstance(name, str)
        or not isinstance(private, bool)
        or not isinstance(default_branch, str)
        or not default_branch
    ):
        return None
    return Repository(repository_id, name, private, default_branch)


def _expiry(value: Any) -> Optional[float]:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


class GitHubApp:
    """One client per use; ``transport`` replaces the network in tests."""

    def __init__(
        self,
        app: App,
        *,
        transport: Optional[httpx.BaseTransport] = None,
        clock: Callable[[], float] = time.time,
    ):
        self.app = app
        self.transport = transport
        self.clock = clock
        #: Whose hour GitHub counts a token's requests for: the app's for each that this client
        #: signed, an installation's for each that it minted.
        self._asking: dict[str, int] = {}

    # -- plumbing ----------------------------------------------------------------------------

    def app_token(self) -> str:
        """The app's JSON Web Token (RS256), signed with the key that only the API reads."""
        now = int(self.clock())
        try:
            token = jwt.encode(
                {
                    "iat": now - JWT_SKEW_SECONDS,
                    "exp": now + JWT_SECONDS,
                    "iss": self.app.app_id,
                },
                self.app.private_key,
                algorithm="RS256",
            )
        except (ValueError, TypeError, jwt.PyJWTError) as error:
            log.error("The GitHub App's private key could not sign a token.")
            raise GitHubUnavailable("key") from error
        self._asking[token] = THE_APP
        return token

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=TIMEOUT,
            follow_redirects=False,
            trust_env=False,
            verify=verified(self.app.host),
            transport=self.transport,
            headers={"User-Agent": USER_AGENT},
        )

    def _count(self, bearer: str, response: httpx.Response) -> None:
        """Keep what GitHub's answer says of the hour of the app or of an installation. The token
        of somebody who signs in, and one that a session hands back, have an hour of their own or
        one that this client does not know."""
        asked = self._asking.get(bearer)
        limit, left, anew = (
            response.headers.get(f"x-ratelimit-{name}", "")
            for name in ("limit", "remaining", "reset")
        )
        if asked is None or not (
            limit.isdecimal() and left.isdecimal() and anew.isdecimal()
        ):
            return
        if int(left) < int(limit) // 2:
            _HALF_GONE[asked] = float(anew)
        else:
            _HALF_GONE.pop(asked, None)

    def spares(self, installation_id: int) -> bool:
        """Whether a list may still ask. Lists use one half of what GitHub takes in an hour from
        the app and with an installation's tokens: whoever knows an account's name can ask for
        its list, and its owner's clones, pushes and pull requests need the other half.
        """
        now = self.clock()
        return all(
            _HALF_GONE.get(asked, 0.0) <= now for asked in (THE_APP, installation_id)
        )

    def _api(
        self,
        method: str,
        path: str,
        *,
        bearer: Optional[str],
        body: Optional[Mapping[str, Any]] = None,
    ) -> httpx.Response:
        """One call to the host's REST API; a GET follows a redirect within that API only (a
        renamed or transferred repository answers its old name with one). Without a ``bearer`` it
        asks for what everybody may read."""
        host = self.app.host
        url = host.api + path
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
        }
        if bearer is not None:
            headers["Authorization"] = f"Bearer {bearer}"
        try:
            with self._client() as client:
                for _hop in range(MAX_REDIRECTS + 1):
                    response = client.request(
                        method,
                        url,
                        headers=headers,
                        json=dict(body) if body is not None else None,
                    )
                    if response.status_code not in (301, 302, 307, 308):
                        break
                    location = response.headers.get("location", "")
                    target = urlsplit(location)
                    if (
                        method != "GET"
                        or target.scheme != "https"
                        or target.hostname != host.api_host
                        or not target.path.startswith(host.api_prefix + "/")
                        or target.port not in (None, 443)
                    ):
                        raise GitHubUnavailable("redirect")
                    url = location
                else:
                    raise GitHubUnavailable("redirect")
                response.read()
        except httpx.HTTPError as error:
            log.warning("GitHub could not be reached (%s).", type(error).__name__)
            raise GitHubUnavailable("network") from error
        if len(response.content) > MAX_ANSWER_BYTES:
            raise GitHubUnavailable("size")
        if bearer is not None:
            self._count(bearer, response)
        if response.status_code >= 500 or _too_many(response):
            log.warning("GitHub answered %s.", response.status_code)
            raise GitHubUnavailable("status")
        return response

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        try:
            value = response.json()
        except ValueError as error:
            raise GitHubUnavailable("answer") from error
        if not isinstance(value, dict):
            raise GitHubUnavailable("answer")
        return value

    # -- the app and its installations ---------------------------------------------------------

    def installation_id(self, full_name: str) -> int:
        """The installation of the app that covers the repository; NotAvailable when none."""
        response = self._api(
            "GET", f"/repos/{full_name}/installation", bearer=self.app_token()
        )
        if response.status_code == 404:
            raise NotAvailable()
        if response.status_code in (401, 403):
            log.error(
                "GitHub refused the GitHub App's token (%s).", response.status_code
            )
            raise GitHubUnavailable("app")
        if response.status_code != 200:
            raise GitHubUnavailable("status")
        installation = self._json(response).get("id")
        if isinstance(installation, bool) or not isinstance(installation, int):
            raise GitHubUnavailable("answer")
        return installation

    def mint(
        self,
        installation_id: int,
        permissions: Mapping[str, str],
        *,
        repository_id: Optional[int] = None,
        repository_name: Optional[str] = None,
    ) -> InstallationToken:
        """A token of the installation for one repository (by id, or by its name for the first
        check of a binding) with exactly these permissions."""
        body: dict[str, Any] = {"permissions": dict(permissions)}
        if repository_id is not None:
            body["repository_ids"] = [repository_id]
        elif repository_name is not None:
            body["repositories"] = [repository_name]
        else:  # never a token for every repository of the installation
            raise ValueError("A token is narrowed to one repository.")
        response = self._api(
            "POST",
            f"/app/installations/{installation_id}/access_tokens",
            bearer=self.app_token(),
            body=body,
        )
        if response.status_code in (404, 422):
            raise NotAvailable()
        if response.status_code in (401, 403):
            log.error(
                "GitHub refused to mint an installation token (%s).",
                response.status_code,
            )
            raise GitHubUnavailable("app")
        if response.status_code != 201:
            raise GitHubUnavailable("status")
        answer = self._json(response)
        token, expires_at = answer.get("token"), _expiry(answer.get("expires_at"))
        repositories = answer.get("repositories")
        if (
            not isinstance(token, str)
            or not token
            or expires_at is None
            or not isinstance(repositories, list)
            or len(repositories) != 1
            or not isinstance(repositories[0], dict)
        ):
            if isinstance(token, str) and token:
                self.revoke(token)
            raise GitHubUnavailable("answer")
        granted = answer.get("permissions")
        full_name = repositories[0].get("full_name")
        if (
            not isinstance(granted, dict)
            or {k: v for k, v in granted.items() if k != "metadata"}
            != {k: v for k, v in permissions.items() if k != "metadata"}
            or not isinstance(full_name, str)
            or (
                repository_id is not None and repositories[0].get("id") != repository_id
            )
        ):
            # A token wider than asked, or for another repository, is never used.
            self.revoke(token)
            raise GitHubUnavailable("answer")
        self._asking[token] = installation_id
        return InstallationToken(
            token=token, expires_at=expires_at, full_name=full_name
        )

    def revoke(self, token: str) -> bool:
        """Revoke an installation token; best effort (an hour's expiry bounds it anyway)."""
        try:
            response = self._api("DELETE", "/installation/token", bearer=token)
        except GitHubUnavailable:
            log.warning(
                "An installation token could not be revoked; it expires on its own."
            )
            return False
        if response.status_code not in (204, 401):
            log.warning(
                "GitHub answered %s to a token's revocation.", response.status_code
            )
            return False
        return True

    def repository(self, full_name: str, token: str) -> Repository:
        response = self._api("GET", f"/repos/{full_name}", bearer=token)
        if response.status_code in (401, 403, 404):
            raise NotAvailable()
        if response.status_code != 200:
            raise GitHubUnavailable("status")
        repository = _repository(self._json(response))
        if repository is None:
            raise GitHubUnavailable("answer")
        return repository

    def permission(
        self, full_name: str, account_id: int, login: str, token: str
    ) -> str:
        """The account's base permission on the repository (``none`` when it has none).

        GitHub answers for whoever holds the login now, and a login can pass to another account
        (a rename frees the old one), so the answer counts only when it names the linked account
        by its id: an answer for another account, or one that names none, is no access
        (INV-COD-23).
        """
        response = self._api(
            "GET", f"/repos/{full_name}/collaborators/{login}/permission", bearer=token
        )
        if response.status_code in (403, 404):
            return "none"
        if response.status_code != 200:
            raise GitHubUnavailable("status")
        answer = self._json(response)
        user = answer.get("user")
        answered = user.get("id") if isinstance(user, dict) else None
        if (
            isinstance(answered, bool)
            or not isinstance(answered, int)
            or answered != account_id
        ):
            return "none"
        value = answer.get("permission")
        return value if isinstance(value, str) else "none"

    def access(
        self,
        installation_id: int,
        login: str,
        *,
        account_id: int,
        repository_id: Optional[int] = None,
        full_name: str,
    ) -> Access:
        """The access of the linked account (its id and the login it was linked under) to the
        repository, checked with a token narrowed to that repository and to ``metadata``
        (read), which is revoked before this returns."""
        name = full_name.split("/", 1)[1]
        check = self.mint(
            installation_id,
            {"metadata": "read"},
            repository_id=repository_id,
            repository_name=None if repository_id is not None else name,
        )
        try:
            repository = self.repository(check.full_name, check.token)
            if repository_id is not None and repository.id != repository_id:
                raise NotAvailable()
            permission = self.permission(
                repository.full_name, account_id, login, check.token
            )
        finally:
            self.revoke(check.token)
        return Access(repository=repository, permission=permission)

    # -- lists to choose from (tasks T256; INV-COD-61) -----------------------------------------

    def account_installation(
        self, login: str, *, account_id: Optional[int] = None
    ) -> int:
        """The installation of the app on an account: on the linked one, which GitHub's answer
        must name by its id, or else on an organisation or another person. NotAvailable when
        there is none, or when it is suspended."""
        for kind in ("users",) if account_id is not None else ("orgs", "users"):
            response = self._api(
                "GET", f"/{kind}/{login}/installation", bearer=self.app_token()
            )
            if response.status_code == 404:
                continue
            if response.status_code != 200:
                log.error(
                    "GitHub refused the GitHub App's token (%s).", response.status_code
                )
                raise GitHubUnavailable("app")
            answer = self._json(response)
            installation, holder = answer.get("id"), answer.get("account")
            if (
                isinstance(installation, bool)
                or not isinstance(installation, int)
                or not isinstance(holder, dict)
            ):
                raise GitHubUnavailable("answer")
            if answer.get("suspended_at") is not None or (
                account_id is not None and holder.get("id") != account_id
            ):
                break
            return installation
        raise NotAvailable()

    @contextmanager
    def surveying(self, installation_id: int) -> Iterator[str]:
        """A token that reads the metadata of one installation's repositories and nothing else,
        revoked at the end. It is the only token that is not narrowed to one repository, since
        a list of them cannot be asked for otherwise."""
        if not self.spares(installation_id):
            raise GitHubUnavailable("limit")
        response = self._api(
            "POST",
            f"/app/installations/{installation_id}/access_tokens",
            bearer=self.app_token(),
            body={"permissions": {"metadata": "read"}},
        )
        if response.status_code in (404, 422):
            raise NotAvailable()
        if response.status_code != 201:
            log.error(
                "GitHub refused to mint an installation token (%s).",
                response.status_code,
            )
            raise GitHubUnavailable("app")
        answer = self._json(response)
        token = answer.get("token")
        if not isinstance(token, str) or not token:
            raise GitHubUnavailable("answer")
        self._asking[token] = installation_id
        try:
            if answer.get("permissions") != {"metadata": "read"}:
                # A token wider than asked is never used.
                raise GitHubUnavailable("answer")
            yield token
        finally:
            self.revoke(token)

    def installation_repositories(
        self, token: str, *, pages: int
    ) -> tuple[list[ListedRepository], bool]:
        """The repositories that an installation covers, up to ``pages`` of them, and whether
        these are all."""
        found: list[ListedRepository] = []
        for page in range(1, pages + 1):
            if page > 1 and not self.spares(self._asking[token]):
                break
            response = self._api(
                "GET",
                f"/installation/repositories?per_page={REPOSITORIES_PER_PAGE}&page={page}",
                bearer=token,
            )
            if response.status_code != 200:
                raise GitHubUnavailable("status")
            answer = self._json(response)
            rows, total = answer.get("repositories"), answer.get("total_count")
            if not isinstance(rows, list) or not isinstance(total, int):
                raise GitHubUnavailable("answer")
            for row in rows:
                repository = _repository(row)
                if repository is not None:
                    found.append(
                        ListedRepository(
                            repository,
                            archived=row.get("archived") is True,
                            pushed_at=_expiry(row.get("pushed_at")),
                        )
                    )
            if not rows or page * REPOSITORIES_PER_PAGE >= total:
                return found, True
        return found, False

    def organizations(
        self, login: str, token: Optional[str], *, most: int
    ) -> list[str]:
        """The organisations that an account shows itself a member of, by name. Everybody may read
        them; who asks without a token shares GitHub's small number of such requests."""
        response = self._api(
            "GET", f"/users/{login}/orgs?per_page={most}", bearer=token
        )
        if response.status_code != 200:
            raise GitHubUnavailable("status")
        return [
            row["login"]
            for row in self._rows(response)
            if isinstance(row, dict) and isinstance(row.get("login"), str)
        ]

    def branches(
        self, full_name: str, token: str, *, pages: int
    ) -> tuple[list[str], bool]:
        """The names of a repository's branches, up to ``pages`` of them, and whether these are
        all."""
        found: list[str] = []
        for page in range(1, pages + 1):
            response = self._api(
                "GET",
                f"/repos/{full_name}/branches?per_page={BRANCHES_PER_PAGE}&page={page}",
                bearer=token,
            )
            if response.status_code in (401, 403, 404):
                raise NotAvailable()
            if response.status_code != 200:
                raise GitHubUnavailable("status")
            rows = self._rows(response)
            found.extend(
                row["name"]
                for row in rows
                if isinstance(row, dict) and isinstance(row.get("name"), str)
            )
            if len(rows) < BRANCHES_PER_PAGE:
                return found, True
        return found, False

    @staticmethod
    def _rows(response: httpx.Response) -> list[Any]:
        try:
            value = response.json()
        except ValueError as error:
            raise GitHubUnavailable("answer") from error
        if not isinstance(value, list):
            raise GitHubUnavailable("answer")
        return value

    # -- pull requests (tasks T074; INV-COD-25) ----------------------------------------------

    def _pull_request(
        self, value: Any, full_name: str, head: str, base: str
    ) -> PullRequest:
        """GitHub's pull request, checked: of this repository, from ``head`` into ``base``,
        with its address on the operator's git host (Core never answers a link to anywhere
        else).
        """
        if not isinstance(value, dict):
            raise GitHubUnavailable("answer")
        number, url, draft = (
            value.get("number"),
            value.get("html_url"),
            value.get("draft"),
        )
        head_ref = (
            value.get("head", {}).get("ref")
            if isinstance(value.get("head"), dict)
            else None
        )
        base_ref = (
            value.get("base", {}).get("ref")
            if isinstance(value.get("base"), dict)
            else None
        )
        if (
            isinstance(number, bool)
            or not isinstance(number, int)
            or number <= 0
            or not isinstance(url, str)
            or url.lower() != f"{self.app.host.web}/{full_name}/pull/{number}".lower()
            or head_ref != head
            or base_ref != base
            or not isinstance(draft, bool)
        ):
            raise GitHubUnavailable("answer")
        return PullRequest(number=number, url=url, head=head, base=base, draft=draft)

    def find_pull_request(
        self, full_name: str, head: str, base: str, token: str
    ) -> Optional[PullRequest]:
        """The open pull request from the repository's own branch ``head`` into ``base``, if
        there is one."""
        query = urlencode(
            {
                "state": "open",
                "head": f"{full_name.split('/', 1)[0]}:{head}",
                "base": base,
                "per_page": "1",
            }
        )
        response = self._api("GET", f"/repos/{full_name}/pulls?{query}", bearer=token)
        if response.status_code in (401, 403, 404):
            raise NotAvailable()
        if response.status_code != 200:
            raise GitHubUnavailable("status")
        try:
            found = response.json()
        except ValueError as error:
            raise GitHubUnavailable("answer") from error
        if not isinstance(found, list):
            raise GitHubUnavailable("answer")
        if not found:
            return None
        return self._pull_request(found[0], full_name, head, base)

    def open_pull_request(
        self,
        full_name: str,
        *,
        head: str,
        base: str,
        title: str,
        body: Optional[str],
        draft: bool,
        token: str,
    ) -> PullRequest:
        """A pull request from the repository's own branch ``head`` into ``base``; a refusal
        raises ``PullRequestRefused`` with its kind."""
        request: dict[str, Any] = {
            "title": title,
            "head": head,
            "base": base,
            "draft": draft,
        }
        if body:
            request["body"] = body
        response = self._api(
            "POST", f"/repos/{full_name}/pulls", bearer=token, body=request
        )
        if response.status_code in (401, 403, 404):
            raise NotAvailable()
        if response.status_code == 422:
            raise PullRequestRefused(_refusal_kind(response))
        if response.status_code != 201:
            raise GitHubUnavailable("status")
        return self._pull_request(self._json(response), full_name, head, base)

    # -- an owner's sign-in ------------------------------------------------------------------

    def authorize_url(self, state: str, verifier: str) -> str:
        """GitHub's sign-in address for the app, with the state and the PKCE challenge. GitHub
        sends the browser back to the callback address that the operator registered."""
        query = urlencode(
            {
                "client_id": self.app.client_id,
                "state": state,
                "code_challenge": pkce_challenge(verifier),
                "code_challenge_method": "S256",
                "allow_signup": "false",
            }
        )
        return f"{self.app.host.web}/login/oauth/authorize?{query}"

    def exchange(self, code: str, verifier: str) -> str:
        """The user access token for a sign-in's code; SignInFailed when GitHub refuses it."""
        try:
            with self._client() as client:
                response = client.post(
                    f"{self.app.host.web}/login/oauth/access_token",
                    headers={"Accept": "application/json"},
                    data={
                        "client_id": self.app.client_id,
                        "client_secret": self.app.client_secret,
                        "code": code,
                        "code_verifier": verifier,
                    },
                )
        except httpx.HTTPError as error:
            log.warning(
                "GitHub's sign-in could not be reached (%s).", type(error).__name__
            )
            raise GitHubUnavailable("network") from error
        if response.status_code >= 500:
            raise GitHubUnavailable("status")
        try:
            answer = response.json()
        except ValueError as error:
            raise SignInFailed() from error
        token = answer.get("access_token") if isinstance(answer, dict) else None
        if response.status_code != 200 or not isinstance(token, str) or not token:
            raise SignInFailed()
        return token

    def account(self, user_token: str) -> tuple[int, str]:
        """The signed-in account's id and login."""
        response = self._api("GET", "/user", bearer=user_token)
        if response.status_code in (401, 403):
            raise SignInFailed()
        if response.status_code != 200:
            raise GitHubUnavailable("status")
        answer = self._json(response)
        account_id, login = answer.get("id"), answer.get("login")
        if (
            isinstance(account_id, bool)
            or not isinstance(account_id, int)
            or account_id <= 0
            or not isinstance(login, str)
            or not login
        ):
            raise GitHubUnavailable("answer")
        return account_id, login

    def delete_user_token(self, user_token: str) -> bool:
        """Delete the user token at once: Core keeps no token of the user."""
        credentials = base64.b64encode(
            f"{self.app.client_id}:{self.app.client_secret}".encode()
        ).decode("ascii")
        try:
            with self._client() as client:
                response = client.request(
                    "DELETE",
                    f"{self.app.host.api}/applications/{self.app.client_id}/token",
                    headers={
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": API_VERSION,
                        "Authorization": f"Basic {credentials}",
                    },
                    json={"access_token": user_token},
                )
        except httpx.HTTPError:
            log.warning("A user token could not be deleted; it is not kept.")
            return False
        if response.status_code != 204:
            log.warning(
                "GitHub answered %s to a user token's deletion.", response.status_code
            )
            return False
        return True
