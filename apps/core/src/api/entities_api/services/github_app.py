"""Core's client of the operator's GitHub App (spec 016 phase 2c; contracts/git-push.md, 2 and 6).

The operator registers one GitHub App for the deployment, with the repository permissions Contents
(read and write) and Metadata (read) and nothing else. Its private key and its client secret are
files that only Core's API reads: the key signs the app's short-lived JSON Web Tokens and never
leaves this process (INV-COD-23). This module:

- finds a repository's installation of the app, with the app's JSON Web Token;
- checks an account's access to a repository with a token narrowed to that repository and to
  ``metadata`` (read), revoked at once;
- mints the installation token of a session or of a clone, narrowed to one repository and to
  ``contents`` read or write, and revokes tokens;
- completes an owner's sign-in: the code's exchange with the state's PKCE verifier, the account's
  id and login, and the user token's deletion.

Every call goes to ``api.github.com`` or ``github.com`` over HTTPS verified against public roots,
without the deployment's proxy settings, and follows no redirect to another host. No token is
stored or logged: a failure is logged by its kind, never with a header, a body or a token.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

log = logging.getLogger(__name__)

HOST = "github.com"
API = "https://api.github.com"
WEB = "https://github.com"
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


class GitHubUnavailable(Exception):
    """GitHub could not be reached, refused the app, or answered something unexpected."""


class NotAvailable(Exception):
    """The repository does not exist, the app is not installed on it, or the account cannot
    reach it. One exception for all three, so that a caller cannot tell them apart."""


class SignInFailed(Exception):
    """GitHub refused the sign-in's code, for whatever reason."""


@dataclass(frozen=True)
class App:
    """The operator's app: its id, its client id, its slug and the two secrets' contents."""

    app_id: str
    client_id: str
    slug: str
    private_key: str = field(repr=False)
    client_secret: str = field(repr=False)


@dataclass(frozen=True)
class Repository:
    id: int
    full_name: str
    private: bool
    default_branch: str


@dataclass(frozen=True)
class InstallationToken:
    """A token of the app's installation, narrowed to one repository; never stored."""

    token: str = field(repr=False)
    expires_at: float
    #: The repository's current full name, as the token's answer gives it (a rename or a
    #: transfer changes it; the id does not).
    full_name: str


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


def pkce_challenge(verifier: str) -> str:
    """RFC 7636's ``S256`` challenge of a verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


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

    # -- plumbing ----------------------------------------------------------------------------

    def app_token(self) -> str:
        """The app's JSON Web Token (RS256), signed with the key that only the API reads."""
        now = int(self.clock())
        try:
            return jwt.encode(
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

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=TIMEOUT,
            follow_redirects=False,
            trust_env=False,
            transport=self.transport,
            headers={"User-Agent": USER_AGENT},
        )

    def _api(
        self,
        method: str,
        path: str,
        *,
        bearer: str,
        body: Optional[Mapping[str, Any]] = None,
    ) -> httpx.Response:
        """One call to the REST API; a GET follows a redirect within ``api.github.com`` only
        (a renamed or transferred repository answers its old name with one)."""
        url = API + path
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "Authorization": f"Bearer {bearer}",
        }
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
                        or target.hostname != "api.github.com"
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
        if response.status_code >= 500 or response.status_code == 429:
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
        answer = self._json(response)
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
            raise GitHubUnavailable("answer")
        return Repository(repository_id, name, private, default_branch)

    def permission(self, full_name: str, login: str, token: str) -> str:
        """The account's base permission on the repository (``none`` when it has none)."""
        response = self._api(
            "GET", f"/repos/{full_name}/collaborators/{login}/permission", bearer=token
        )
        if response.status_code in (403, 404):
            return "none"
        if response.status_code != 200:
            raise GitHubUnavailable("status")
        value = self._json(response).get("permission")
        return value if isinstance(value, str) else "none"

    def access(
        self,
        installation_id: int,
        login: str,
        *,
        repository_id: Optional[int] = None,
        full_name: str,
    ) -> Access:
        """The account's access to the repository, checked with a token narrowed to that
        repository and to ``metadata`` (read), which is revoked before this returns."""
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
            permission = self.permission(repository.full_name, login, check.token)
        finally:
            self.revoke(check.token)
        return Access(repository=repository, permission=permission)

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
        return f"{WEB}/login/oauth/authorize?{query}"

    def exchange(self, code: str, verifier: str) -> str:
        """The user access token for a sign-in's code; SignInFailed when GitHub refuses it."""
        try:
            with self._client() as client:
                response = client.post(
                    f"{WEB}/login/oauth/access_token",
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
                    f"{API}/applications/{self.app.client_id}/token",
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
