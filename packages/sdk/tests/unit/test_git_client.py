"""The owner's GitHub link client over scripted routes (spec 016 phase 2c, contracts section 2)."""

import json

import httpx
import pytest

from projectdavid import Entity
from projectdavid.clients.git_client import GitClient

LINK = {
    "host": "github.com",
    "account_id": 42,
    "login": "octocat",
    "linked_at": "2026-12-19T10:00:00Z",
}


def _client(handler):
    client = GitClient(base_url="https://project-david.test", api_key="pd-key")
    client.client.close()
    client.client = httpx.Client(
        base_url=client.base_url,
        headers={"X-API-Key": client.api_key},
        transport=httpx.MockTransport(handler),
    )
    return client


def test_the_entity_offers_the_client():
    entity = Entity(base_url="https://project-david.test", api_key="pd-key")
    assert isinstance(entity.git, GitClient)
    assert entity.git is entity.git


def test_a_link_is_started_completed_read_and_deleted_with_the_owners_key():
    seen = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        seen.append(
            (request.method, request.url.path, body, request.headers["X-API-Key"])
        )
        if request.method == "POST" and request.url.path.endswith("/github"):
            return httpx.Response(
                201,
                json={
                    "authorize_url": "https://github.com/login/oauth/authorize?state=s",
                    "expires_at": "2026-12-19T10:10:00Z",
                },
            )
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json=LINK)

    with _client(handler) as client:
        started = client.start_github_link()
        assert started["authorize_url"].startswith("https://github.com/")
        assert client.complete_github_link("code-1", "state-1") == LINK
        assert client.retrieve_github_link() == LINK
        assert client.delete_github_link() is None
    assert [(method, path, body) for method, path, body, _ in seen] == [
        ("POST", "/v1/git/links/github", None),
        (
            "POST",
            "/v1/git/links/github/complete",
            {"code": "code-1", "state": "state-1"},
        ),
        ("GET", "/v1/git/links/github", None),
        ("DELETE", "/v1/git/links/github", None),
    ]
    assert {key for *_, key in seen} == {"pd-key"}


def test_no_link_reads_as_none_and_other_refusals_raise():
    answers = iter(
        [
            httpx.Response(404, json={"detail": "Git account link not found"}),
            httpx.Response(404, json={"detail": "Not Found"}),
            httpx.Response(
                403, json={"detail": "Git for coding sessions is not enabled."}
            ),
        ]
    )

    with _client(lambda request: next(answers)) as client:
        assert client.retrieve_github_link() is None
        with pytest.raises(httpx.HTTPStatusError):
            client.retrieve_github_link()
        with pytest.raises(httpx.HTTPStatusError):
            client.start_github_link()


def test_a_completion_needs_the_code_and_the_state():
    def handler(request):  # pragma: no cover - nothing is sent
        raise AssertionError("sent")

    with _client(handler) as client:
        for code, state in (("", "s"), ("c", ""), (None, "s"), ("c", None)):
            with pytest.raises(ValueError):
                client.complete_github_link(code, state)


def test_the_repositories_and_branches_that_the_link_reaches_are_listed():
    listed = {
        "host": "github.com",
        "accounts": ["octocat"],
        "repositories": [
            {
                "repository": "github.com/octocat/hello.world",
                "private": True,
                "default_branch": "main",
                "can_push": True,
                "pushed_at": "2026-12-31T10:00:00Z",
            }
        ],
        "complete": True,
    }
    branches = {
        "repository": "github.com/octocat/hello.world",
        "default_branch": "main",
        "branches": ["main", "next"],
        "branch_prefix": "projectdavid/",
        "complete": True,
    }
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, dict(request.url.params)))
        named = request.url.path.endswith("/branches")
        return httpx.Response(200, json=branches if named else listed)

    with _client(handler) as client:
        assert client.list_repositories() == listed
        assert client.list_repositories("acme") == listed
        (choice,) = listed["repositories"]
        assert client.list_branches(choice["repository"]) == branches
        assert client.list_branches("octocat/hello.world") == branches
    lists = "/v1/git/repositories"
    assert seen == [
        ("GET", lists, {}),
        ("GET", lists, {"account": "acme"}),
        ("GET", f"{lists}/octocat/hello.world/branches", {}),
        ("GET", f"{lists}/octocat/hello.world/branches", {}),
    ]


@pytest.mark.parametrize(
    "name", ["", "octocat", "octocat/", "../links", "octocat/..", "a/b/c/d", "a/b?c=d"]
)
def test_a_name_that_is_no_repository_asks_for_nothing(name):
    with _client(lambda request: pytest.fail(f"asked {request.url}")) as client:
        with pytest.raises(ValueError):
            client.list_branches(name)


def test_a_refused_list_raises_with_cores_answer():
    refused = {"detail": "Link a GitHub account first."}
    with _client(lambda request: httpx.Response(409, json=refused)) as client:
        with pytest.raises(httpx.HTTPStatusError) as caught:
            client.list_repositories()
    assert caught.value.response.json() == refused
