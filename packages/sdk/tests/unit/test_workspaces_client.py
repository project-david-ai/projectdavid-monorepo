"""The coding workspace client over scripted routes (spec 016, contracts section 2)."""

import base64
import io
import json
import os
import subprocess
import tarfile

import httpx
import pytest

from projectdavid import Entity
from projectdavid.clients.workspaces_client import WorkspacesClient, WorkspaceTooLarge

STATUS = {
    "thread_id": "thread_1",
    "state": "ready",
    "bytes": 12,
    "files": 2,
    "created_at": 1,
    "last_used_at": 2,
    "expires_at": 3,
    "session_live": False,
    "source_sha256": None,
}


def _client(handler):
    client = WorkspacesClient(base_url="https://project-david.test", api_key="pd-key")
    client.client.close()
    client.client = httpx.Client(
        base_url=client.base_url,
        headers={"X-API-Key": client.api_key},
        transport=httpx.MockTransport(handler),
    )
    return client


def test_the_entity_offers_the_client():
    entity = Entity(base_url="https://project-david.test", api_key="pd-key")
    assert isinstance(entity.workspaces, WorkspacesClient)
    assert entity.workspaces is entity.workspaces


def test_create_and_import_put_the_workspace():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=STATUS)

    with _client(handler) as client:
        assert client.create("thread_1") == STATUS
        assert client.import_archive("thread_1", "file_9") == STATUS
    assert seen == [
        ("PUT", "/v1/threads/thread_1/workspace", {}),
        ("PUT", "/v1/threads/thread_1/workspace", {"source_file_id": "file_9"}),
    ]


def test_retrieve_answers_none_only_for_a_missing_workspace():
    def handler(request):
        if request.url.path == "/v1/threads/thread_1/workspace":
            return httpx.Response(404, json={"detail": "Workspace not found"})
        return httpx.Response(404, json={"detail": "Thread not found"})

    with _client(handler) as client:
        assert client.retrieve("thread_1") is None
        with pytest.raises(httpx.HTTPStatusError):
            client.retrieve("thread_other")


def test_export_and_download_diff():
    diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-1\n+2\n"
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        if request.url.path == "/v1/threads/thread_1/workspace/export":
            assert json.loads(request.content) in (
                {"format": "diff"},
                {"format": "archive"},
            )
            return httpx.Response(201, json={"file_id": "file_diff"})
        if request.method == "DELETE":
            return httpx.Response(200, json={"id": "file_diff", "deleted": True})
        assert request.url.path == "/v1/files/file_diff/base64"
        return httpx.Response(
            200, json={"base64": base64.b64encode(diff.encode()).decode()}
        )

    with _client(handler) as client:
        # An export is the caller's file: it stays.
        assert client.export("thread_1", format="archive") == "file_diff"
        assert seen == [("POST", "/v1/threads/thread_1/workspace/export")]
        # A diff downloaded is read, then its exported file is deleted.
        assert client.download_diff("thread_1") == diff
        assert seen[1:] == [
            ("POST", "/v1/threads/thread_1/workspace/export"),
            ("GET", "/v1/files/file_diff/base64"),
            ("DELETE", "/v1/files/file_diff"),
        ]
        with pytest.raises(ValueError):
            client.export("thread_1", format="zip")


def test_the_files_made_for_an_import_or_a_diff_go_whatever_the_answer(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    seen = []
    answers = {
        "PUT": iter([httpx.Response(413, json={"detail": "Too large."})]),
        "GET": iter([httpx.Response(500, json={"detail": "Storage failed."})]),
        "DELETE": iter(
            [
                httpx.Response(200, json={"deleted": True}),
                httpx.Response(200, json={"deleted": True}),
            ]
        ),
    }

    def handler(request):
        seen.append((request.method, request.url.path))
        if request.url.path == "/v1/uploads":
            return httpx.Response(201, json={"id": "file_up"})
        if request.url.path.endswith("/export"):
            return httpx.Response(201, json={"file_id": "file_diff"})
        return next(answers[request.method])

    with _client(handler) as client:
        with pytest.raises(httpx.HTTPStatusError):
            client.upload_directory("thread_1", str(tmp_path), include_ignored=True)
        with pytest.raises(httpx.HTTPStatusError):
            client.download_diff_bytes("thread_1")
    assert seen == [
        ("POST", "/v1/uploads"),
        ("PUT", "/v1/threads/thread_1/workspace"),
        ("DELETE", "/v1/files/file_up"),
        ("POST", "/v1/threads/thread_1/workspace/export"),
        ("GET", "/v1/files/file_diff/base64"),
        ("DELETE", "/v1/files/file_diff"),
    ]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(503, json={"detail": "Retry the request."}),
        httpx.ConnectError("refused"),
    ],
)
def test_a_delete_that_fails_never_hides_the_answer(tmp_path, answer, caplog):
    (tmp_path / "a.txt").write_text("a")

    def handler(request):
        if request.url.path == "/v1/uploads":
            return httpx.Response(201, json={"id": "file_up"})
        if request.method == "DELETE":
            if isinstance(answer, Exception):
                raise answer
            return answer
        return httpx.Response(200, json=STATUS)

    with _client(handler) as client:
        assert (
            client.upload_directory("thread_1", str(tmp_path), include_ignored=True)
            == STATUS
        )
    assert "File file_up was not deleted" in caplog.text


def test_delete_is_quiet_for_a_missing_workspace_and_raises_while_in_use():
    answers = iter(
        [
            httpx.Response(204),
            httpx.Response(404, json={"detail": "Workspace not found"}),
            httpx.Response(409, json={"detail": "The workspace is in use."}),
        ]
    )

    def handler(request):
        assert request.method == "DELETE"
        return next(answers)

    with _client(handler) as client:
        assert client.delete("thread_1") is None
        assert client.delete("thread_1") is None
        with pytest.raises(httpx.HTTPStatusError):
            client.delete("thread_1")


def test_a_thread_id_cannot_climb_the_path():
    with _client(lambda request: httpx.Response(500)) as client:
        with pytest.raises(ValueError):
            client.create("../users")


def _git(directory, *args):
    subprocess.run(
        ["git", "-C", str(directory), *args],
        check=True,
        capture_output=True,
        env=dict(
            os.environ,
            GIT_AUTHOR_NAME="t",
            GIT_AUTHOR_EMAIL="t@example.invalid",
            GIT_COMMITTER_NAME="t",
            GIT_COMMITTER_EMAIL="t@example.invalid",
        ),
    )


def _uploads(handler_log):
    def handler(request):
        if request.url.path == "/v1/uploads":
            body = request.read()
            handler_log.append(body)
            return httpx.Response(201, json={"id": "file_up"})
        if request.method == "DELETE":
            # The archive goes once the workspace holds it.
            assert request.url.path == "/v1/files/file_up"
            handler_log.append("deleted")
            return httpx.Response(200, json={"id": "file_up", "deleted": True})
        assert json.loads(request.content) == {"source_file_id": "file_up"}
        return httpx.Response(200, json=STATUS)

    return handler


def _members(upload_body):
    start = upload_body.index(b"\x1f\x8b")
    payload = upload_body[start : upload_body.rindex(b"\r\n--")]
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        return {member.name: member for member in archive.getmembers()}


@pytest.mark.skipif(
    subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
    reason="git is not installed",
)
def test_upload_directory_packs_what_git_lists_without_dot_git(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("build/\n")
    (tmp_path / "app.py").write_text("print(1)\n")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "out.bin").write_bytes(b"\0" * 10)
    (tmp_path / "new.txt").write_text("untracked, not ignored\n")
    _git(tmp_path, "add", ".gitignore", "app.py")
    _git(tmp_path, "commit", "-q", "-m", "one")
    log = []

    with _client(_uploads(log)) as client:
        assert client.upload_directory("thread_1", str(tmp_path)) == STATUS

    assert log[1:] == ["deleted"]
    members = _members(log[0])
    assert set(members) == {".gitignore", "app.py", "new.txt"}
    assert all(m.uname == "" and m.uid == 0 for m in members.values())
    assert b'filename="workspace.tar.gz"' in log[0]
    assert b"Content-Type: application/gzip" in log[0]


def test_upload_directory_outside_git_takes_every_file_but_dot_git(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "b.txt").write_text("b")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("not a repository")
    log = []

    with _client(_uploads(log)) as client:
        client.upload_directory("thread_1", str(tmp_path), include_ignored=True)

    assert set(_members(log[0])) == {"a/b.txt"}


def test_upload_directory_refuses_before_uploading_when_too_large(tmp_path):
    (tmp_path / "big.bin").write_bytes(b"\0" * 2048)

    def handler(request):
        raise AssertionError("nothing may be sent")

    with _client(handler) as client:
        with pytest.raises(WorkspaceTooLarge):
            client.upload_directory(
                "thread_1", str(tmp_path), include_ignored=True, max_bytes=1024
            )


def test_create_from_repository_puts_the_repository_and_only_the_given_names():
    seen = []
    bound = dict(
        STATUS,
        repository="github.com/acme/app",
        branch="projectdavid/fix-parser",
        base_commit="b" * 40,
    )

    def handler(request):
        seen.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json=bound)

    with _client(handler) as client:
        assert client.create_from_repository("thread_1", "github.com/acme/app") == bound
        client.create_from_repository(
            "thread_1", "github.com/acme/app", branch="fix-parser", base="main"
        )
        with pytest.raises(ValueError):
            client.create_from_repository("thread_1", "")
    assert seen == [
        (
            "PUT",
            "/v1/threads/thread_1/workspace",
            {"repository": "github.com/acme/app"},
        ),
        (
            "PUT",
            "/v1/threads/thread_1/workspace",
            {
                "repository": "github.com/acme/app",
                "branch": "fix-parser",
                "base": "main",
            },
        ),
    ]


def test_open_pull_request_posts_only_the_given_fields_and_answers_cores_record():
    seen = []
    opened = {
        "number": 7,
        "url": "https://github.com/acme/app/pull/7",
        "head": "projectdavid/fix-parser",
        "base": "main",
        "draft": False,
        "created": True,
    }

    def handler(request):
        seen.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(201, json=opened)

    with _client(handler) as client:
        assert client.open_pull_request("thread_1", "Fix the parser") == opened
        client.open_pull_request(
            "thread_1", "Fix the parser", body="Why", base="develop", draft=True
        )
        for title in ("", "   ", None):
            with pytest.raises(ValueError):
                client.open_pull_request("thread_1", title)
    path = "/v1/threads/thread_1/workspace/pull-request"
    assert seen == [
        ("POST", path, {"title": "Fix the parser", "draft": False}),
        (
            "POST",
            path,
            {
                "title": "Fix the parser",
                "draft": True,
                "body": "Why",
                "base": "develop",
            },
        ),
    ]


def test_open_pull_request_raises_cores_refusal():
    def handler(request):
        return httpx.Response(
            409, json={"detail": "The session's branch is not on GitHub yet."}
        )

    with _client(handler) as client:
        with pytest.raises(httpx.HTTPStatusError) as raised:
            client.open_pull_request("thread_1", "Fix the parser")
    assert raised.value.response.status_code == 409
