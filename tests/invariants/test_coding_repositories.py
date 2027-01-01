"""The repositories and branches that an owner can start a coding workspace from (spec 016, FR-121;
contracts/git-push.md, section 12): INV-COD-61, and what the lists keep of INV-COD-22 and
INV-COD-23.

The operator's app meets the scripted GitHub of ``test_coding_git.py``, here with what a list asks
for: on which accounts the app is installed, which repositories an installation covers (in pages,
with their number), the organisations that an account shows, the linked account's access to each
repository, and a repository's branches. A token that is minted for a whole installation reads the
repositories' metadata and nothing else here, as GitHub grants it, and every token is live until it
is revoked. What reached GitHub, in which order, and which tokens are still live when the owner has
the answer is read from the script.
"""

from __future__ import annotations

import importlib
import json
import logging
import time

import httpx
import pytest
from invariant_support import answer, principal
from projectdavid_orm import Base
from redis.exceptions import ConnectionError as RedisDown

from src.api.entities_api.services import coding_git, coding_repositories, github_app
from src.api.entities_api.services.github_app import (
    BRANCHES_PER_PAGE,
    REPOSITORIES_PER_PAGE,
)

git = importlib.import_module("test_coding_git")
routes = importlib.import_module(
    "src.api.entities_api.routers.git_repositories_router"
)
app_key = git.app_key
git_env = git.git_env

LOGIN, ACCOUNT_ID = git.LOGIN, git.ACCOUNT_ID
#: The installation on the linked account itself, and the one on the organisation ``acme``.
OWN, ACME = 31, git.INSTALLATION
NOT_AVAILABLE = (422, coding_repositories.TEXT_BRANCHES)
UNAVAILABLE = (503, coding_git.TEXT_UNAVAILABLE)
#: The answer for every account but the linked one of which nothing is shown, whatever the reason.
NOTHING = (
    None,
    {"host": "github.com", "accounts": [], "repositories": [], "complete": False},
)


class ListingGitHub(git.ScriptedGitHub):
    """The scripted GitHub with what a list asks for; the rest is the class above it."""

    def __init__(self, public_key):
        super().__init__(public_key)
        self.installations.clear()
        self.repositories.clear()
        #: Who has the app installed: the account's name in lower case -> its kind, id,
        #: installation and whether the installation is suspended.
        self.holders: dict[str, dict] = {}
        #: The organisations that the linked account shows itself a member of; None answers 502.
        self.shown: list | None = []
        #: The linked account's level on a repository, where it is not the one of the script.
        self.levels: dict[str, str] = {}
        self.names: dict[str, list] = {}
        #: A number in place of an installation's own ``total_count``.
        self.total: int | None = None
        #: Called with each request before it is answered.
        self.watch = None
        #: What GitHub takes in an hour from the app (0) and with the tokens of an installation,
        #: where it says so, and how much of it was asked; the hour ends at ``anew``.
        self.hour: dict[int, int] = {}
        self.spent: dict[int, int] = {}
        self.anew = time.time() + 1800

    def install(self, login, account_id, installation, *, kind="orgs", suspended=None):
        self.holders[login.lower()] = {
            "kind": kind,
            "id": installation,
            "account": {"login": login, "id": account_id},
            "suspended_at": suspended,
        }

    def add(self, full_name, installation, *, private=True, level=None, **about):
        """A repository that the installation covers, pushed to last at ``pushed``."""
        pushed = about.pop("pushed", None)
        row = {
            "id": 1000 + len(self.repositories),
            "full_name": full_name,
            "private": private,
            "default_branch": "main",
            "archived": False,
            "pushed_at": git._github_time(pushed) if pushed else None,
            **about,
        }
        self.repositories[full_name] = row
        self.installations[full_name] = installation
        if level is not None:
            self.levels[full_name] = level
        self.names[full_name] = [row["default_branch"]]
        return row

    def asked(self, ending="", method="GET"):
        """The paths of the requests that ended so, in order."""
        return [
            r.url.path
            for r in self.requests
            if r.method == method and r.url.path.endswith(ending)
        ]

    def handle(self, request):
        if self.watch is not None:
            self.watch(request)
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        minted = [m["installation"] for m in self.minted if m["token"] == bearer]
        asks = minted[0] if minted else 0
        reply = None if self.down or self.limited else self._of_a_list(request)
        if reply is None:
            reply = super().handle(request)
        else:
            self.requests.append(request)
        if asks not in self.hour:
            return reply
        self.spent[asks] = self.spent.get(asks, 0) + 1
        left = self.hour[asks] - self.spent[asks]
        if left < 0:
            reply = httpx.Response(403, json={"message": "API rate limit exceeded"})
        reply.headers.update(
            {
                "x-ratelimit-limit": str(self.hour[asks]),
                "x-ratelimit-remaining": str(max(0, left)),
                "x-ratelimit-reset": str(int(self.anew)),
            }
        )
        return reply

    def _of_a_list(self, request):
        parts = request.url.path.split("/")[1:]
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        live = self.live.get(bearer)
        if parts[0] in ("users", "orgs") and parts[2:] == ["installation"]:
            self._app_token(request)
            holder = self.holders.get(parts[1].lower())
            if holder is None or holder["kind"] != parts[0]:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json=holder)
        if request.method == "POST" and parts[:2] == ["app", "installations"]:
            body = json.loads(request.content)
            if "repository_ids" in body or "repositories" in body:
                return None
            self._app_token(request)
            self.count += 1
            token = f"ghs_mintedCanary{self.count:04d}"
            granted = dict(body["permissions"])
            if self.wider:
                granted["contents"] = "read"
            self.live[token] = {"installation": int(parts[2]), "granted": granted}
            self.minted.append(
                {"installation": int(parts[2]), "body": body, "token": token}
            )
            return httpx.Response(
                201,
                json={
                    "token": token,
                    "expires_at": git._github_time(time.time() + 3600),
                    "permissions": granted,
                    "repository_selection": "selected",
                },
            )
        if parts == ["installation", "repositories"]:
            if live is None or "installation" not in live:
                return httpx.Response(401)
            covered = self._covered(live)
            size, page = (int(request.url.params[n]) for n in ("per_page", "page"))
            assert size <= 100
            return httpx.Response(
                200,
                json={
                    "total_count": len(covered) if self.total is None else self.total,
                    "repositories": covered[(page - 1) * size : page * size],
                },
            )
        if parts[0] == "users" and parts[2:] == ["orgs"]:
            if bearer and live is None:
                return httpx.Response(401)
            if self.shown is None:
                return httpx.Response(502)
            most = int(request.url.params["per_page"])
            return httpx.Response(200, json=[{"login": n} for n in self.shown[:most]])
        if parts[0] != "repos" or live is None:
            return None
        full_name = "/".join(parts[1:3])
        if parts[3:4] == ["collaborators"]:
            if "installation" in live and self.repositories.get(
                full_name
            ) not in self._covered(live):
                return httpx.Response(404)
            level = self.levels.get(full_name, self.permission.get(parts[4]))
            if level is None:
                return httpx.Response(404)
            holder = {"login": parts[4], "id": self.accounts.get(parts[4], ACCOUNT_ID)}
            return httpx.Response(200, json={"permission": level, "user": holder})
        if parts[3:] == ["branches"]:
            if "contents" not in live["granted"]:
                return httpx.Response(403, json={"message": "Resource not accessible"})
            if self.repositories[full_name]["id"] != live["repository_id"]:
                return httpx.Response(404)
            size, page = (int(request.url.params[n]) for n in ("per_page", "page"))
            assert size <= 100
            names = self.names[full_name][(page - 1) * size : page * size]
            return httpx.Response(200, json=[{"name": name} for name in names])
        return None

    def _covered(self, live):
        return [
            row
            for name, row in self.repositories.items()
            if self.installations[name] == live["installation"]
        ]


class Counting(git.FakeRedis):
    """Redis as the lists count an owner's requests in it."""

    async def incr(self, key):
        self.data[key] = self.data.get(key, 0) + 1
        return self.data[key]

    async def expire(self, key, seconds):
        self.ex[key] = seconds


@pytest.fixture
def github(app_key, monkeypatch):
    """GitHub for every client of the app that Core makes: only the network is replaced."""
    scripted = ListingGitHub(app_key[1])
    original = github_app.GitHubApp.__init__

    def init(self, app, *, transport=None, clock=time.time):
        original(self, app, transport=transport or scripted.transport(), clock=clock)

    monkeypatch.setattr(github_app.GitHubApp, "__init__", init)
    monkeypatch.setattr(github_app, "_HALF_GONE", {})
    monkeypatch.setattr(coding_repositories, "_ORGANIZATIONS", {})
    return scripted


@pytest.fixture
def owner(db, make, git_env, github):
    """An owner who linked ``octocat``, with the app on that account."""
    user = make.user()
    git._link_row(db, user.id)
    github.install(LOGIN, ACCOUNT_ID, OWN, kind="users")
    return user


def _list(db, user, account=None, redis=None):
    return answer(
        routes.list_repositories,
        account=account,
        db=db,
        auth_key=principal(user.id),
        redis=redis or Counting(),
    )


def _branches(db, user, repository, redis=None):
    account, name = repository.split("/")
    return answer(
        routes.list_branches,
        account,
        name,
        db=db,
        auth_key=principal(user.id),
        redis=redis or Counting(),
    )


def _names(listed):
    return [row["repository"].removeprefix("github.com/") for row in listed]


# --- the repositories of the linked account itself -------------------------------------------------


@pytest.mark.invariant("INV-COD-61")
def test_the_linked_accounts_own_repositories_are_listed_the_last_pushed_to_first(
    db, owner, github
):
    now = time.time()
    github.add("octocat/old", OWN, pushed=now - 9000)
    github.add("octocat/new", OWN, pushed=now - 10, private=False)
    github.add("octocat/never", OWN, default_branch="trunk")
    github.add("octocat/also-never", OWN)
    # Nothing can be pushed to an archived repository, and a name or a default branch that a
    # workspace's route refuses is not offered.
    github.add("octocat/done", OWN, pushed=now, archived=True)
    github.add("octocat/odd name", OWN, pushed=now)
    github.add("octocat/odd-branch", OWN, pushed=now, default_branch="a..b")
    # Of another installation: not in this account's list.
    github.add("acme/app", ACME, pushed=now)
    # A description that is not whole is not shown, and the others are.
    github.add("octocat/halved", OWN, pushed=now)["default_branch"] = None

    status, listed = _list(db, owner)

    assert status is None
    assert listed["host"] == "github.com" and listed["accounts"] == [LOGIN]
    assert listed["complete"] is True
    assert listed["repositories"] == [
        {
            "repository": "github.com/octocat/new",
            "private": False,
            "default_branch": "main",
            "can_push": True,
            "pushed_at": git._github_time(now - 10),
        },
        {
            "repository": "github.com/octocat/old",
            "private": True,
            "default_branch": "main",
            "can_push": True,
            "pushed_at": git._github_time(now - 9000),
        },
        {
            "repository": "github.com/octocat/also-never",
            "private": True,
            "default_branch": "main",
            "can_push": True,
            "pushed_at": None,
        },
        {
            "repository": "github.com/octocat/never",
            "private": True,
            "default_branch": "trunk",
            "can_push": True,
            "pushed_at": None,
        },
    ]
    # Named, it is the same list, and whether the account's organisations have the app is not
    # asked then.
    github.shown = ["acme"]
    github.install("acme", 7, ACME)
    github.requests.clear()
    assert _list(db, owner, "OctoCat") == (None, listed)
    assert github.asked("/orgs/acme/installation") == github.asked("/orgs") == []


@pytest.mark.invariant("INV-COD-61")
def test_an_account_that_took_over_the_login_or_has_no_app_shows_nothing(
    db, owner, github
):
    github.add("octocat/app", OWN)
    empty = {
        "host": "github.com",
        "accounts": [],
        "repositories": [],
        "complete": True,
    }
    # Somebody else holds the linked login now: nothing is even minted for the installation.
    github.install(LOGIN, ACCOUNT_ID + 1, OWN, kind="users")
    assert _list(db, owner) == (None, empty) and github.minted == []
    # A suspended installation, and none at all.
    github.install(LOGIN, ACCOUNT_ID, OWN, kind="users", suspended="2026-12-31")
    assert _list(db, owner) == (None, empty) and github.minted == []
    github.holders.clear()
    assert _list(db, owner) == (None, empty) and github.minted == []


# --- another account's repositories: only what the linked account can work with there ---------------


@pytest.mark.invariant("INV-COD-61")
def test_another_accounts_repositories_show_only_what_the_linked_account_can_work_with(
    db, owner, github
):
    now = time.time()
    github.install("acme", 7, ACME)
    github.permission.clear()
    github.add("acme/admin", ACME, level="admin", pushed=now - 1)
    github.add("acme/write", ACME, level="write", private=False, pushed=now - 2)
    github.add("acme/read", ACME, level="read", pushed=now - 3)
    # Anybody can read a public repository: that the app is on it is not said.
    github.add("acme/public", ACME, level="read", private=False)
    github.add("acme/none", ACME, level="none")
    github.add("acme/hidden", ACME)  # GitHub answers 404 for the account
    github.add("acme/odd", ACME, level="owner")  # a level that this code does not know

    status, listed = _list(db, owner, "acme")

    assert status is None and listed["accounts"] == ["acme"] and listed["complete"]
    assert [
        (row["repository"], row["private"], row["can_push"])
        for row in listed["repositories"]
    ] == [
        ("github.com/acme/admin", True, True),
        ("github.com/acme/write", False, True),
        ("github.com/acme/read", True, False),
    ]
    # A level counts for the linked account's id alone: the login has passed to someone else.
    github.accounts[LOGIN] = ACCOUNT_ID + 1
    assert _list(db, owner, "acme") == NOTHING
    # An account of which nothing may be shown reads like one without the app, and like one that
    # does not exist.
    del github.accounts[LOGIN]
    github.levels = {name: "none" for name in github.levels}
    assert _list(db, owner, "acme") == NOTHING
    github.holders.pop("acme")
    assert _list(db, owner, "acme") == NOTHING
    assert _list(db, owner, "nobody") == NOTHING
    # A person's repositories are found like an organisation's.
    github.install("hubot", 8, 90, kind="users")
    github.add("hubot/shared", 90, level="write")
    assert _names(_list(db, owner, "hubot")[1]["repositories"]) == ["hubot/shared"]


@pytest.mark.invariant("INV-COD-61")
def test_the_organisations_that_the_account_shows_are_looked_at_without_being_named(
    db, owner, github
):
    now = time.time()
    github.permission.clear()
    github.add("octocat/mine", OWN, pushed=now - 5)
    github.install("acme", 7, ACME)
    github.add("acme/app", ACME, level="write", pushed=now - 1)
    github.add("acme/theirs", ACME, level="none", pushed=now)
    github.install("quiet", 9, 91)
    github.add("quiet/secret", 91, level="none")
    github.shown = ["acme", "quiet", "no-app", "../users/evil", None]

    status, listed = _list(db, owner)

    assert status is None and listed["complete"] is True
    assert listed["accounts"] == [LOGIN, "acme"]
    assert _names(listed["repositories"]) == ["acme/app", "octocat/mine"]
    assert not any("evil" in str(r.url) for r in github.requests)
    # Organisations that cannot be read leave the account's own list, which says so.
    github.shown = None
    status, listed = _list(db, owner)
    assert status is None and listed["complete"] is False
    assert _names(listed["repositories"]) == ["octocat/mine"]


@pytest.mark.invariant("INV-COD-61")
def test_the_organisations_are_looked_at_although_the_app_is_not_on_the_account_itself(
    db, owner, github, monkeypatch
):
    github.holders.clear()
    github.permission.clear()
    github.install("acme", 7, ACME)
    github.add("acme/app", ACME, level="write")
    github.shown = ["acme"]

    status, listed = _list(db, owner)

    assert status is None and listed["complete"] is True
    assert listed["accounts"] == ["acme"]
    assert _names(listed["repositories"]) == ["acme/app"]
    # Everybody may read who shows what, so no installation is asked for it.
    (asked,) = [r for r in github.requests if r.url.path.endswith("/orgs")]
    assert "authorization" not in asked.headers
    # Where that cannot be read, the list does not say that it is whole.
    monkeypatch.setattr(coding_repositories, "_ORGANIZATIONS", {})
    github.shown = None
    status, listed = _list(db, owner)
    assert status is None and listed["repositories"] == []
    assert listed["complete"] is False
    # By its name, the linked account is looked at alone.
    github.requests.clear()
    status, listed = _list(db, owner, LOGIN)
    assert status is None and listed["complete"] is True
    assert github.asked("/orgs") == []


@pytest.mark.invariant("INV-COD-61")
def test_organisations_asked_for_without_a_token_are_asked_for_seldom(
    db, make, owner, github
):
    """GitHub answers a whole server 60 of such requests in an hour."""
    github.holders.clear()
    github.install("acme", 7, ACME)
    github.add("acme/app", ACME, level="write")
    github.shown = ["acme"]
    moment = [1000.0]

    def listed(user):
        found = coding_repositories.repositories(db, user.id, clock=lambda: moment[0])
        return _names(found["repositories"]), found["complete"]

    for _ in range(3):
        assert listed(owner) == (["acme/app"], True)
    assert github.asked("/orgs") == [f"/users/{LOGIN}/orgs"]
    # Each account has its own, and what is listed is GitHub's answer of the moment.
    other = make.user()
    git._link_row(db, other.id, account_id="77", login="hubot")
    github.shown = []
    assert listed(other) == ([], True)
    github.levels["acme/app"] = "none"
    assert listed(owner) == ([], True)
    assert len(github.asked("/orgs")) == 2
    # After some minutes they are asked for again, and a failure is not kept.
    moment[0] += coding_repositories.ORGANIZATIONS_SECONDS
    github.shown = None
    assert listed(owner) == listed(owner) == ([], False)
    assert len(github.asked("/orgs")) == 4
    assert coding_repositories._ORGANIZATIONS == {}
    # An account with an installation of its own has a token to ask with, and does.
    github.install(LOGIN, ACCOUNT_ID, OWN, kind="users")
    github.shown = []
    assert listed(owner) == listed(owner) == ([], True)
    assert len(github.asked("/orgs")) == 6
    assert coding_repositories._ORGANIZATIONS == {}


@pytest.mark.invariant("INV-COD-61")
def test_one_organisation_that_fails_does_not_take_the_list_with_it(
    db, owner, github, monkeypatch
):
    github.add("octocat/mine", OWN)
    for name, installation in (("first", 51), ("second", 52)):
        github.install(name, installation, installation)
        github.add(f"{name}/app", installation, level="write")
    github.shown = ["first", "second"]
    repositories = github_app.GitHubApp.installation_repositories

    def failing(self, token, *, pages):
        if github.live[token]["installation"] == 51:
            raise github_app.GitHubUnavailable("status")
        return repositories(self, token, pages=pages)

    monkeypatch.setattr(github_app.GitHubApp, "installation_repositories", failing)
    status, listed = _list(db, owner)
    assert status is None and listed["complete"] is False
    assert sorted(_names(listed["repositories"])) == ["octocat/mine", "second/app"]
    # By its name it reads like an account without the app.
    assert _list(db, owner, "first") == _list(db, owner, "nobody") == NOTHING
    # Nor does an organisation take it along of which GitHub does not even say whether the app is
    # there. Asked for by its name, that one has no answer.
    answered = github._of_a_list
    github._of_a_list = lambda request: (
        httpx.Response(502)
        if request.url.path == "/orgs/third/installation"
        else answered(request)
    )
    github.shown = ["third", "second"]
    status, listed = _list(db, owner)
    assert status is None and listed["complete"] is False
    assert sorted(_names(listed["repositories"])) == ["octocat/mine", "second/app"]
    assert _list(db, owner, "third") == UNAVAILABLE
    # The linked account's own list has no other answer to give.
    github.holders[LOGIN]["id"] = 51
    assert _list(db, owner) == UNAVAILABLE
    assert github.live == {}


@pytest.mark.invariant("INV-COD-61")
def test_one_check_that_fails_does_not_take_the_others_with_it(db, owner, github):
    github.install("acme", 7, ACME)
    for name in ("one", "two", "three"):
        github.add(f"acme/{name}", ACME, level="write")
    answered = github._of_a_list

    def failing(request):
        if request.url.path == f"/repos/acme/two/collaborators/{LOGIN}/permission":
            return httpx.Response(502)
        return answered(request)

    github._of_a_list = failing
    for account in ("acme", None):
        github.shown = ["acme"]
        status, listed = _list(db, owner, account)
        assert status is None and listed["complete"] is False
        assert sorted(_names(listed["repositories"])) == ["acme/one", "acme/three"]
    assert github.live == {}


# --- the tokens, the record and the connection ------------------------------------------------------


@pytest.mark.invariant("INV-COD-61", "INV-COD-23")
def test_a_list_is_asked_for_with_a_token_for_metadata_alone_that_is_gone_before_the_answer(
    db, owner, github, caplog, monkeypatch
):
    caplog.set_level(logging.DEBUG)
    github.add("octocat/list-canary", OWN)
    github.names["octocat/list-canary"].append("branch-canary")
    github.install("org-canary", 7, ACME)
    github.add("org-canary/list-canary", ACME, level="write")
    github.shown = ["org-canary"]
    before = {
        table.name: db.execute(table.select()).all()
        for table in Base.metadata.sorted_tables
    }

    assert len(_list(db, owner)[1]["repositories"]) == 2

    assert [(m["installation"], m["body"]) for m in github.minted] == [
        (OWN, {"permissions": {"metadata": "read"}}),
        (ACME, {"permissions": {"metadata": "read"}}),
    ]
    assert github.live == {} and github.revoked == [m["token"] for m in github.minted]
    assert len(_branches(db, owner, "octocat/list-canary")[1]["branches"]) == 2
    # Nothing of the lists is stored or logged.
    for table in Base.metadata.sorted_tables:
        assert db.execute(table.select()).all() == before[table.name], table.name
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "-canary" not in logged
    for secret in [m["token"] for m in github.minted] + [git.CLIENT_SECRET]:
        assert secret not in logged

    # A token wider than asked is revoked, and no list is asked for with it.
    github.requests.clear()
    github.wider = True
    assert _list(db, owner) == UNAVAILABLE
    assert github.live == {} and github.asked("/installation/repositories") == []
    github.wider = False
    # One whose use fails is revoked as well.
    monkeypatch.setattr(
        github_app.GitHubApp,
        "installation_repositories",
        lambda self, token, pages: (_ for _ in ()).throw(RuntimeError("broken")),
    )
    with pytest.raises(RuntimeError):
        coding_repositories.repositories(db, owner.id)
    assert github.live == {}


@pytest.mark.invariant("INV-COD-61")
def test_nothing_of_the_database_is_held_while_github_answers(db, owner, github):
    held = []
    github.watch = lambda request: held.append(db.in_transaction())
    github.add("octocat/app", OWN)
    assert _list(db, owner)[0] is None
    assert _branches(db, owner, "octocat/app")[0] is None
    assert len(held) > 6 and not any(held)


# --- bounds -----------------------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-61")
def test_a_long_list_ends_at_its_pages_and_says_that_there_are_more(db, owner, github):
    most = coding_repositories.MAX_REPOSITORY_PAGES * REPOSITORIES_PER_PAGE
    now = time.time()
    for number in range(most):
        github.add(f"octocat/r{number:04d}", OWN, pushed=now - number)
    status, listed = _list(db, owner)
    assert status is None and listed["complete"] is True
    assert _names(listed["repositories"]) == [
        f"octocat/r{number:04d}" for number in range(most)
    ]
    github.add("octocat/one-more", OWN, pushed=now)
    github.requests.clear()
    status, listed = _list(db, owner)
    assert status is None and listed["complete"] is False
    assert len(listed["repositories"]) == most
    assert "octocat/one-more" not in _names(listed["repositories"])
    assert (
        len(github.asked("/installation/repositories"))
        == coding_repositories.MAX_REPOSITORY_PAGES
    )
    # A count that GitHub gives too high ends at the first empty page.
    for name in [n for n in github.repositories if n > "octocat/r0009"]:
        del github.repositories[name]
    github.total = 10_000
    github.requests.clear()
    status, listed = _list(db, owner)
    assert status is None and len(listed["repositories"]) == 11
    assert listed["complete"] is True
    assert len(github.asked("/installation/repositories")) == 2


@pytest.mark.invariant("INV-COD-61")
def test_another_accounts_access_is_asked_for_a_bounded_number_of_repositories(
    db, owner, github
):
    now, most = time.time(), coding_repositories.MAX_CHECKS
    github.install("acme", 7, ACME)
    for number in range(most + 5):
        github.add(f"acme/r{number:04d}", ACME, level="write", pushed=now + number)
    status, listed = _list(db, owner, "acme")
    assert status is None and listed["complete"] is False
    # Those pushed to last are the ones that are looked at.
    assert _names(listed["repositories"]) == [
        f"acme/r{number:04d}" for number in range(most + 4, 4, -1)
    ]
    assert len(github.asked("/permission")) == most
    # Where none of them may be shown, the answer does not say either that there are many: an
    # account without the app answers the same.
    github.levels = dict.fromkeys(github.levels, "none")
    assert _list(db, owner, "acme") == _list(db, owner, "nobody") == NOTHING
    # An organisation that the account shows itself a member of is no reason either.
    github.shown = ["acme"]
    assert _list(db, owner)[1]["complete"] is True


@pytest.mark.invariant("INV-COD-61")
def test_lists_leave_half_of_an_hour_to_clones_pushes_and_pull_requests(
    db, make, owner, github, git_env
):
    """Whoever knows the name of an account with the app can ask for its list, and GitHub counts
    that for the account's own installation."""
    now = time.time()
    github.permission.clear()
    github.install("acme", 7, ACME)
    for number in range(90):
        github.add(f"acme/r{number:04d}", ACME, level="write", pushed=now - number)
    github.hour[ACME] = 120

    def bind(name):
        try:
            coding_git.prepare_binding(
                db, owner.id, "thread_1", f"github.com/{name}", None, None
            )
        except coding_git.GitFailure as failure:
            return failure.status_code, failure.text
        return None

    status, listed = _list(db, owner, "acme")
    # What was found while half of the hour was left, and that there is more.
    assert status is None and listed["complete"] is False
    assert 50 <= len(listed["repositories"]) < 90
    assert github.spent[ACME] <= 60 + coding_repositories.CHECKS_AT_ONCE + 2
    # No other list of it is begun, whoever asks, and none of its branches.
    other = make.user()
    git._link_row(db, other.id)
    minted = len(github.minted)
    assert _list(db, other, "acme") == _list(db, other, "nobody") == NOTHING
    # Nor is anybody told that the app is there, or that there is such a repository.
    assert _branches(db, owner, "acme/r0001") == NOT_AVAILABLE
    assert _branches(db, owner, "acme/missing") == NOT_AVAILABLE
    assert len(github.minted) == minted
    # A workspace is made all the same.
    assert bind("acme/r0001") is None
    # The linked account's own list goes on and says that it is not whole.
    github.add("octocat/mine", OWN)
    github.shown = ["acme"]
    status, listed = _list(db, owner)
    assert status is None and listed["complete"] is False
    assert _names(listed["repositories"]) == ["octocat/mine"]
    # Lists begin again once the hour is over, or as soon as GitHub says that more is left.
    github.hour[ACME], github.spent[ACME] = 1000, 600
    assert bind("acme/r0001") is None
    assert _list(db, owner, "acme") == NOTHING
    github.anew = time.time() - 1
    assert bind("acme/r0001") is None
    assert len(_list(db, owner, "acme")[1]["repositories"]) == 90
    github.anew = time.time() + 1800
    assert bind("acme/r0001") is None
    assert _list(db, owner, "acme") == NOTHING
    github.spent[ACME] = 0
    assert bind("acme/r0001") is None
    assert len(_list(db, owner, "acme")[1]["repositories"]) == 90
    # The app's own hour, which every owner shares, is kept in the same way.
    github.anew, github.spent = time.time() + 1800, {0: 11}
    github.hour = {0: 20}
    assert _list(db, other, "acme") == NOTHING
    assert _list(db, other) == UNAVAILABLE
    assert bind("acme/r0001") is None


@pytest.mark.invariant("INV-COD-61")
def test_lists_look_at_the_hour_of_the_app_and_of_an_installation_alone(
    db, owner, github
):
    """GitHub says of every token how much of its hour is left: also of the one with which
    somebody links their account, and of those that the sessions hand back."""
    github.add("octocat/app", OWN)
    app = coding_git.require_enabled(owner.id).app
    github.user_tokens["ghu_mine"] = (ACCOUNT_ID, LOGIN)
    github.live["ghs_returned"] = {"installation": OWN, "granted": {}}
    answered, left = github.handle, [100]

    def handle(request):
        reply = answered(request)
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        if bearer in ("ghu_mine", "ghs_returned"):
            reply.headers["x-ratelimit-limit"] = "5000"
            reply.headers["x-ratelimit-remaining"] = str(left[0])
            reply.headers["x-ratelimit-reset"] = str(int(github.anew))
        return reply

    github.handle = handle
    assert github_app.GitHubApp(app).account("ghu_mine") == (ACCOUNT_ID, LOGIN)
    assert coding_git.revoke(app, ["ghs_returned"])
    assert "ghs_returned" in github.revoked
    assert _list(db, owner)[0] is None and github_app._HALF_GONE == {}
    # And a token with much left does not take away what is known of the app's own hour.
    github_app._HALF_GONE[github_app.THE_APP] = time.time() + 1800
    left[0] = 4999
    assert github_app.GitHubApp(app).account("ghu_mine") == (ACCOUNT_ID, LOGIN)
    assert _list(db, owner) == UNAVAILABLE


@pytest.mark.invariant("INV-COD-61")
def test_a_long_list_stops_between_its_pages_where_half_of_the_hour_is_gone(
    db, owner, github
):
    for number in range(4 * REPOSITORIES_PER_PAGE):
        github.add(f"octocat/r{number:04d}", OWN)
    github.hour[OWN] = 4
    status, listed = _list(db, owner)
    assert status is None and listed["complete"] is False
    assert len(listed["repositories"]) == 3 * REPOSITORIES_PER_PAGE


@pytest.mark.invariant("INV-COD-61", "INV-COD-23")
@pytest.mark.parametrize("limited", git.LIMITED, ids=("none_left", "wait", "words"))
def test_a_refusal_because_too_much_was_asked_is_no_answer_about_a_repository(
    db, owner, github, limited
):
    github.install("acme", 7, ACME)
    github.add("acme/app", ACME, level="write")
    answered = github._of_a_list

    def permission_limited(request):
        if request.url.path.endswith("/permission"):
            headers, words = limited
            github.requests.append(request)
            return httpx.Response(403, headers=headers, json={"message": words})
        return answered(request)

    github._of_a_list = permission_limited
    assert _list(db, owner, "acme") == NOTHING
    assert _branches(db, owner, "acme/app") == NOT_AVAILABLE
    github.add("octocat/mine", OWN)
    github.shown = ["acme"]
    status, listed = _list(db, owner)
    assert status is None and listed["complete"] is False
    assert _names(listed["repositories"]) == ["octocat/mine"]
    assert github.live == {}


@pytest.mark.invariant("INV-COD-61")
def test_a_list_ends_with_what_it_has_when_its_time_is_over(
    db, owner, github, monkeypatch
):
    monkeypatch.setattr(coding_repositories, "CHECKS_AT_ONCE", 1)  # one after the other
    github.add("octocat/mine", OWN)
    for name, installation in (("first", 51), ("second", 52)):
        github.install(name, installation, installation)
        github.add(f"{name}/one", installation, level="write")
        github.add(f"{name}/two", installation, level="write")
    github.shown = ["first", "second"]
    moment = [1000.0]

    def watch(request):
        # The time passes while the first organisation's first repository is looked at.
        if request.url.path.endswith("/permission"):
            moment[0] += coding_repositories.LIST_SECONDS

    github.watch = watch
    listed = coding_repositories.repositories(db, owner.id, clock=lambda: moment[0])
    assert listed["complete"] is False
    assert _names(listed["repositories"]) == ["first/one", "octocat/mine"]
    assert not any("second" in path for path in github.asked())
    # What was not looked at of one account alone is said as well.
    listed = coding_repositories.repositories(
        db, owner.id, "second", clock=lambda: moment[0]
    )
    assert _names(listed["repositories"]) == ["second/one"]
    assert listed["complete"] is False and github.live == {}


@pytest.mark.invariant("INV-COD-61")
def test_an_owners_lists_are_counted_before_github_is_asked(
    db, make, owner, github, monkeypatch, caplog
):
    github.add("octocat/app", OWN)
    other = make.user()
    git._link_row(db, other.id)
    redis, now = Counting(), [6_000_000.0]
    monkeypatch.setattr(routes.time, "time", lambda: now[0])
    monkeypatch.setattr(coding_repositories, "LISTS_PER_MINUTE", 3)
    for _ in range(2):
        assert _list(db, owner, redis=redis)[0] is None
    assert _branches(db, owner, "octocat/app", redis=redis)[0] is None
    github.requests.clear()
    refused = (429, coding_repositories.TEXT_TOO_MANY)
    assert _list(db, owner, redis=redis) == refused
    assert _branches(db, owner, "octocat/app", redis=redis) == refused
    assert github.requests == []
    # Each owner has their own number, kept under a digest and for the minute only.
    assert _list(db, other, redis=redis)[0] is None
    assert len(redis.data) == 2 and set(redis.ex.values()) == {120}
    assert not any(owner.id in key or other.id in key for key in redis.data)
    now[0] += 60
    assert _list(db, owner, redis=redis)[0] is None

    # A request that cannot be counted is not made.
    class Down(Counting):
        async def incr(self, key):
            raise RedisDown("no connection")

    github.requests.clear()
    assert _list(db, owner, redis=Down()) == UNAVAILABLE
    assert _branches(db, owner, "octocat/app", redis=Down()) == UNAVAILABLE
    assert github.requests == []


# --- who may ask, and GitHub's failures -------------------------------------------------------------


@pytest.mark.invariant("INV-COD-61", "INV-COD-22")
def test_a_list_needs_gits_switch_a_link_and_a_valid_name(
    db, make, owner, github, git_env
):
    github.add("octocat/app", OWN)
    unlinked = make.user()
    first = (409, coding_git.TEXT_LINK_FIRST)
    assert _list(db, unlinked) == first
    assert _branches(db, unlinked, "octocat/app") == first
    invalid = (422, coding_git.TEXT_INVALID)
    for name in ("", "-acme", "acme/app", "../acme", "a" * 40, "acme?x=1", "acmé"):
        assert _list(db, owner, name) == invalid, name
    for name in ("octocat/app.git", "octo cat/app", "octocat/..", "octocat/a b"):
        assert _branches(db, owner, name) == invalid, name
    off = (403, coding_git.TEXT_NOT_ENABLED)
    git_env(CODING_GIT_OWNERS=unlinked.id)
    redis = Counting()
    assert _list(db, owner, redis=redis) == off
    assert _branches(db, owner, "octocat/app", redis=redis) == off
    git_env(CODING_GIT_ENABLED="false")
    assert _list(db, unlinked, redis=redis) == off
    assert github.requests == [] and redis.data == {}


@pytest.mark.invariant("INV-COD-61")
def test_a_github_that_does_not_answer_is_said_to_be_unavailable(db, owner, github):
    github.add("octocat/app", OWN)
    github.down = True
    assert _list(db, owner) == UNAVAILABLE
    assert _list(db, owner, "acme") == UNAVAILABLE
    assert _branches(db, owner, "octocat/app") == UNAVAILABLE


@pytest.mark.invariant("INV-COD-61")
def test_the_lists_are_served_to_the_owner_of_the_key(db, owner, github, monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.entities_api.dependencies import get_api_key, get_redis

    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    app.dependency_overrides[get_api_key] = lambda: principal(owner.id)
    redis = Counting()
    app.dependency_overrides[get_redis] = lambda: redis
    github.add("octocat/app.js", OWN)
    github.install("acme", 7, ACME)
    github.add("acme/app", ACME, level="read")
    client = TestClient(app)
    reply = client.get("/v1/git/repositories")
    assert reply.status_code == 200
    assert reply.json() == {
        "host": "github.com",
        "accounts": [LOGIN],
        "repositories": [
            {
                "repository": "github.com/octocat/app.js",
                "private": True,
                "default_branch": "main",
                "can_push": True,
                "pushed_at": None,
            }
        ],
        "complete": True,
    }
    reply = client.get("/v1/git/repositories", params={"account": "acme"})
    assert _names(reply.json()["repositories"]) == ["acme/app"]
    reply = client.get("/v1/git/repositories/octocat/app.js/branches")
    assert reply.status_code == 200 and reply.json() == {
        "repository": "github.com/octocat/app.js",
        "default_branch": "main",
        "branches": ["main"],
        "branch_prefix": "projectdavid/",
        "complete": True,
    }
    missing = client.get("/v1/git/repositories/octocat/missing/branches")
    assert (missing.status_code, missing.json()["detail"]) == NOT_AVAILABLE
    assert sum(redis.data.values()) == 4


# --- branches ---------------------------------------------------------------------------------------


@pytest.mark.invariant("INV-COD-61", "INV-COD-23")
def test_a_repositorys_branches_begin_with_the_default_one(db, owner, github, git_env):
    github.add("octocat/app", OWN, default_branch="trunk")
    github.names["octocat/app"] = ["zeta", "Alpha", "trunk", "beta", "a..b", "-x", "é"]
    git_env(CODING_GIT_BRANCH_PREFIX="agents/")
    assert _branches(db, owner, "octocat/app") == (
        None,
        {
            "repository": "github.com/octocat/app",
            "default_branch": "trunk",
            "branches": ["trunk", "Alpha", "beta", "zeta"],
            "branch_prefix": "agents/",
            "complete": True,
        },
    )
    # The account's access first, with a token for metadata; then the branches, with one that
    # reads this repository's contents. Both are gone.
    repository_id = github.repositories["octocat/app"]["id"]
    assert [m["body"] for m in github.minted] == [
        {"permissions": {"metadata": "read"}, "repositories": ["app"]},
        {"permissions": {"contents": "read"}, "repository_ids": [repository_id]},
    ]
    assert github.live == {} and len(github.revoked) == 2

    # Without the default branch on the pages that were read it is still the first.
    github.names["octocat/app"] = ["alpha"]
    assert _branches(db, owner, "octocat/app")[1]["branches"] == ["trunk", "alpha"]
    most = coding_repositories.MAX_BRANCH_PAGES * BRANCHES_PER_PAGE
    github.names["octocat/app"] = [f"b{number:04d}" for number in range(most + 1)]
    github.requests.clear()
    status, listed = _branches(db, owner, "octocat/app")
    assert status is None and listed["complete"] is False
    assert len(listed["branches"]) == most + 1 and "b0500" not in listed["branches"]
    assert len(github.asked("/branches")) == coding_repositories.MAX_BRANCH_PAGES


@pytest.mark.invariant("INV-COD-61", "INV-COD-22")
def test_branches_are_read_only_where_the_linked_account_could_clone(db, owner, github):
    github.install("acme", 7, ACME)
    github.permission.clear()
    github.add("acme/read", ACME, level="read")
    github.add("acme/public", ACME, level="none", private=False)
    github.add("acme/none", ACME, level="none")
    github.add("acme/taken", ACME, level="write")
    assert _branches(db, owner, "acme/read")[1]["branches"] == ["main"]
    assert _branches(db, owner, "acme/public")[1]["branches"] == ["main"]
    github.requests.clear()
    # No access, no app on it and no such repository read the same.
    assert _branches(db, owner, "acme/none") == NOT_AVAILABLE
    assert _branches(db, owner, "acme/missing") == NOT_AVAILABLE
    github.accounts[LOGIN] = ACCOUNT_ID + 1  # somebody else holds the login now
    assert _branches(db, owner, "acme/taken") == NOT_AVAILABLE
    assert github.asked("/branches") == [] and github.tokens(contents="read") == [
        m["token"]
        for m in github.minted
        if m["body"]["permissions"] == {"contents": "read"}
    ]
    assert len(github.tokens(contents="read")) == 2 and github.live == {}
