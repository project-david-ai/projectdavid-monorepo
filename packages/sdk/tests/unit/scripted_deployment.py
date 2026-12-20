"""A scripted Core for the tests of ``projectdavid-code``: the routes it calls, over real HTTP.

It serves on 127.0.0.1 from a thread, records every request, keeps the Assistants, threads,
workspaces (the files of each imported archive), messages and Runs that it was asked for, and
answers a Run's stream and a workspace's diff from the test's script. A Run's stream sends a
keepalive comment every 50 ms while it stalls, as Core does every 15 seconds, so that it sees at
once when the client closes it. The owner's messages to a working Run (steering, tasks T079) wait
for the script's turn boundaries, as Core keeps them.
"""

from __future__ import annotations

import base64
import io
import itertools
import json
import re
import subprocess
import tarfile
import threading
import time
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

NOW = 1_766_000_000

# -- a repository and a Run that the tests share --------------------------------------------

FIX = (
    b"diff --git a/calc.py b/calc.py\n"
    b"--- a/calc.py\n"
    b"+++ b/calc.py\n"
    b"@@ -1,2 +1,2 @@\n"
    b" def add(a, b):\n"
    b"-    return a - b\n"
    b"+    return a + b\n"
)
NOTES = (
    b"diff --git a/NOTES.md b/NOTES.md\n"
    b"new file mode 100644\n"
    b"--- /dev/null\n"
    b"+++ b/NOTES.md\n"
    b"@@ -0,0 +1 @@\n"
    b"+add() adds.\n"
)
EDIT = (
    "--- a/calc.py\n+++ b/calc.py\n@@ -2 +2 @@\n-    return a - b\n+    return a + b\n"
)
FRAMES = [
    {"type": "content", "content": "Let me run the tests."},
    {
        "type": "coding_call",
        "action_id": "act_1",
        "tool": "terminal",
        "operation": "command",
        "mode": "build",
        "command": "python -m pytest -q",
    },
    {"type": "coding_output", "action_id": "act_1", "content": "1 failed\n"},
    {
        "type": "coding_result",
        "action_id": "act_1",
        "outcome": "ok",
        "exit_code": 1,
        "duration_ms": 800,
        "truncated": False,
    },
    {
        "type": "coding_call",
        "action_id": "act_2",
        "tool": "file_editor",
        "operation": "str_replace",
        "mode": "build",
        "path": "/workspace/calc.py",
    },
    {"type": "coding_output", "action_id": "act_2", "content": "FILE VIEW TEXT\n"},
    {
        "type": "coding_edit",
        "action_id": "act_2",
        "path": "/workspace/calc.py",
        "operation": "str_replace",
        "diff": EDIT,
    },
    {
        "type": "coding_result",
        "action_id": "act_2",
        "outcome": "ok",
        "exit_code": None,
        "duration_ms": 5,
        "truncated": False,
    },
    {"type": "content", "content": "Fixed the sign in add()."},
]


def _not_run(action_id: str, outcome: str) -> Dict[str, Any]:
    return {
        "type": "coding_result",
        "action_id": action_id,
        "outcome": outcome,
        "exit_code": None,
        "duration_ms": 0,
        "truncated": False,
    }


def _waits(action_id: str, seconds: float, approved: List[Dict[str, Any]]):
    """Core's wait for the owner's decision on a call, and the frames of each of its ends."""
    return {
        "await": action_id,
        "seconds": seconds,
        "approved": approved,
        "declined": [_not_run(action_id, "declined")],
        "expired": [_not_run(action_id, "expired")],
    }


def approve_frames(seconds: float = 5) -> List[Dict[str, Any]]:
    """A Run in approve mode (tasks T045): a view that runs at once, then a command and a change
    that each wait for the owner's decision and run only with a yes."""
    return [
        {"type": "content", "content": "Let me look first."},
        {
            "type": "coding_call",
            "action_id": "act_1",
            "tool": "file_editor",
            "operation": "view",
            "mode": "approve",
            "path": "/workspace/calc.py",
        },
        {"type": "coding_output", "action_id": "act_1", "content": "FILE VIEW TEXT\n"},
        {
            "type": "coding_result",
            "action_id": "act_1",
            "outcome": "ok",
            "exit_code": None,
            "duration_ms": 3,
            "truncated": False,
        },
        {
            "type": "coding_call",
            "action_id": "act_2",
            "tool": "terminal",
            "operation": "command",
            "mode": "approve",
            "command": "rm -rf build",
        },
        {
            "type": "coding_approval",
            "action_id": "act_2",
            "tool": "terminal",
            "operation": "command",
            "seconds": int(seconds),
            "command": "rm -rf build",
        },
        _waits(
            "act_2",
            seconds,
            [
                {"type": "coding_output", "action_id": "act_2", "content": "REMOVED\n"},
                {
                    "type": "coding_result",
                    "action_id": "act_2",
                    "outcome": "ok",
                    "exit_code": 0,
                    "duration_ms": 9,
                    "truncated": False,
                },
            ],
        ),
        {
            "type": "coding_call",
            "action_id": "act_3",
            "tool": "file_editor",
            "operation": "str_replace",
            "mode": "approve",
            "path": "/workspace/calc.py",
        },
        {
            "type": "coding_approval",
            "action_id": "act_3",
            "tool": "file_editor",
            "operation": "str_replace",
            "seconds": int(seconds),
            "path": "/workspace/calc.py",
            "old_str": "    return a - b",
            "new_str": "    return a + b",
        },
        _waits(
            "act_3",
            seconds,
            [
                {
                    "type": "coding_edit",
                    "action_id": "act_3",
                    "path": "/workspace/calc.py",
                    "operation": "str_replace",
                    "diff": EDIT,
                },
                {
                    "type": "coding_result",
                    "action_id": "act_3",
                    "outcome": "ok",
                    "exit_code": None,
                    "duration_ms": 5,
                    "truncated": False,
                },
            ],
        ),
        {"type": "content", "content": "Fixed the sign in add()."},
    ]


def git(root: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", *arguments], cwd=root, check=True, capture_output=True, text=True
    )
    return done.stdout


def make_repo(root: Path) -> Path:
    """A git repository with a failing test: calc.py subtracts where it should add."""
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "test_calc.py").write_text(
        "from calc import add\n\nassert add(1, 2) == 3\n"
    )
    (root / ".gitignore").write_text("build/\n")
    (root / "build").mkdir()
    (root / "build" / "out.bin").write_bytes(b"\0")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "start")
    return root


class ScriptedDeployment:
    def __init__(self) -> None:
        self.requests: List[Tuple[str, str, Any]] = []
        self.assistants: Dict[str, Dict[str, Any]] = {}
        self.threads: Dict[str, Dict[str, Any]] = {}
        self.deleted_threads: List[str] = []
        self.uploads: Dict[str, bytes] = {}
        self.workspaces: Dict[str, Dict[str, Any]] = {}
        self.messages: Dict[str, Dict[str, Any]] = {}
        self.runs: Dict[str, Dict[str, Any]] = {}
        self.files: Dict[str, bytes] = {}
        #: The ids of the uploads and exports that were deleted, in turn.
        self.deleted_files: List[str] = []
        #: The frames of every Run's stream: dicts, or {"stall": seconds}, {"await": ...},
        #: {"until_steered": n} (wait until n messages were sent) or {"take": True} (a turn
        #: boundary, which takes in the messages that wait).
        self.frames: List[Dict[str, Any]] = []
        #: The frames of the second stream, the third, and so on (then ``frames`` again).
        self.later_frames: List[List[Dict[str, Any]]] = []
        #: The diffs that the exports answer, in turn; the last one repeats.
        self.diffs: List[bytes] = [b""]
        #: The pull requests opened from the workspaces' branches, by thread.
        self.pulls: Dict[str, Dict[str, Any]] = {}
        #: The owner's linked account on the deployment's git host, or None.
        self.link: Optional[Dict[str, Any]] = None
        self.run_status = "completed"
        self.run_error: Optional[str] = None
        #: Refusals by (method, path pattern): a list of (status, detail), used in turn.
        self.refusals: Dict[Tuple[str, str], List[Tuple[int, str]]] = {}
        self.stream_requests: List[Dict[str, Any]] = []
        self.stream_closed = threading.Event()
        self.stream_started = threading.Event()
        #: Approve mode: the calls whose coding_approval frame was sent and that still wait,
        #: and each call's end (approved, declined or expired), as Core keeps them.
        self.waiting: Set[str] = set()
        self.decisions: Dict[str, str] = {}
        #: The calls whose wait ended without a decision, in turn.
        self.expired_calls: List[str] = []
        #: Steering: the texts sent, in turn; the messages that wait, by Run; the ids taken in.
        self.steered: List[str] = []
        self.steering: Dict[str, List[Dict[str, str]]] = {}
        self.taken: List[str] = []
        self._ids = itertools.count(1)
        self._exports = 0
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    # -- the test's view --------------------------------------------------------------------

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "ScriptedDeployment":
        self._thread.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self._server.shutdown()
        self._server.server_close()

    def refuse(self, method: str, pattern: str, status: int, detail: str) -> None:
        self.refusals.setdefault((method, pattern), []).append((status, detail))

    def calls(self, method: str, pattern: str) -> List[Any]:
        """The bodies of the requests whose method and path match."""
        return [
            body
            for seen_method, path, body in self.requests
            if seen_method == method and re.fullmatch(pattern, path)
        ]

    def new_id(self, prefix: str) -> str:
        return f"{prefix}_{next(self._ids)}"

    def left_files(self) -> List[str]:
        """The uploads and exports that are still stored: what the owner's Files would list."""
        stored = list(self.uploads) + list(self.files)
        return [file_id for file_id in stored if file_id not in self.deleted_files]

    # -- the routes -------------------------------------------------------------------------

    def _route(self, method: str, path: str, body: Any, raw: bytes, ctype: str):
        for (refused_method, pattern), answers in self.refusals.items():
            if refused_method == method and re.fullmatch(pattern, path) and answers:
                status, detail = answers.pop(0)
                return status, {"detail": detail}

        if method == "POST" and path == "/v1/assistants":
            assistant = dict(body)
            assistant.update(id=self.new_id("asst"), object="assistant", created_at=NOW)
            self.assistants[assistant["id"]] = assistant
            return 200, assistant
        found = re.fullmatch(r"/v1/assistants/([^/]+)", path)
        if method == "GET" and found:
            assistant = self.assistants.get(found.group(1))
            return (200, assistant) if assistant else (404, {"detail": "Not found"})

        if method == "POST" and path == "/v1/threads":
            thread = {
                "id": self.new_id("thread"),
                "object": "thread",
                "created_at": NOW,
                "meta_data": {},
                "tool_resources": {},
            }
            self.threads[thread["id"]] = thread
            return 200, thread
        found = re.fullmatch(r"/v1/threads/([^/]+)", path)
        if method == "DELETE" and found:
            self.deleted_threads.append(found.group(1))
            self.threads.pop(found.group(1), None)
            return 200, {
                "id": found.group(1),
                "object": "thread.deleted",
                "deleted": True,
            }

        if method == "POST" and path == "/v1/uploads":
            file_id = self.new_id("file")
            self.uploads[file_id] = _multipart_file(ctype, raw)
            return 200, {
                "id": file_id,
                "object": "file",
                "filename": "workspace.tar.gz",
            }

        found = re.fullmatch(r"/v1/threads/([^/]+)/workspace", path)
        if found and found.group(1) not in self.threads:
            return 404, {"detail": "Thread not found"}
        if method == "PUT" and found:
            return self._put_workspace(found.group(1), body)
        if method == "GET" and found:
            workspace = self.workspaces.get(found.group(1))
            if workspace is None:
                return 404, {"detail": "Workspace not found"}
            return 200, workspace["status"]
        found = re.fullmatch(r"/v1/threads/([^/]+)/workspace/pull-request", path)
        if method == "POST" and found:
            return self._pull_request(found.group(1), body)
        if method == "GET" and path == "/v1/git/links/github":
            if self.link is None:
                return 404, {"detail": "Git account link not found"}
            return 200, self.link
        found = re.fullmatch(r"/v1/threads/([^/]+)/workspace/export", path)
        if method == "POST" and found:
            diff = self.diffs[min(self._exports, len(self.diffs) - 1)]
            self._exports += 1
            file_id = self.new_id("file")
            self.files[file_id] = diff
            return 201, {"file_id": file_id}
        found = re.fullmatch(r"/v1/files/([^/]+)/base64", path)
        if (
            method == "GET"
            and found
            and found.group(1) in self.files
            and found.group(1) not in self.deleted_files
        ):
            content = base64.b64encode(self.files[found.group(1)]).decode("ascii")
            return 200, {"file_id": found.group(1), "base64": content}
        found = re.fullmatch(r"/v1/files/([^/]+)", path)
        if method == "DELETE" and found:
            if found.group(1) not in self.left_files():
                return 404, {"detail": "File not found"}
            self.deleted_files.append(found.group(1))
            return 200, {"id": found.group(1), "object": "file", "deleted": True}

        if method == "POST" and path == "/v1/messages":
            message = {
                "id": self.new_id("message"),
                "assistant_id": body["assistant_id"],
                "attachments": [],
                "completed_at": None,
                "content": body["content"],
                "created_at": NOW,
                "incomplete_at": None,
                "incomplete_details": None,
                "meta_data": {},
                "object": "thread.message",
                "role": body["role"],
                "run_id": None,
                "status": "completed",
                "thread_id": body["thread_id"],
            }
            self.messages[message["id"]] = message
            return 200, message

        if method == "POST" and path == "/v1/runs":
            run = {
                "id": body["id"],
                "user_id": "user_1",
                "assistant_id": body["assistant_id"],
                "cancelled_at": None,
                "completed_at": None,
                "created_at": NOW,
                "expires_at": NOW + 3600,
                "failed_at": None,
                "incomplete_details": None,
                "instructions": "",
                "last_error": None,
                "max_completion_tokens": 1000,
                "max_prompt_tokens": 500,
                "meta_data": {},
                "model": body.get("model") or "",
                "object": "thread.run",
                "parallel_tool_calls": False,
                "required_action": None,
                "response_format": "text",
                "started_at": None,
                "status": "queued",
                "thread_id": body["thread_id"],
                "tool_choice": "none",
                "tools": [],
                "temperature": 1.0,
                "top_p": 1.0,
                "tool_resources": {},
            }
            self.runs[run["id"]] = run
            return 200, run
        found = re.fullmatch(r"/v1/actions/([^/]+)/decision", path)
        if method == "POST" and found:
            return self._decide(found.group(1), body)
        found = re.fullmatch(r"/v1/runs/([^/]+)/steering", path)
        if method == "POST" and found:
            return self._steer(found.group(1), body)
        found = re.fullmatch(r"/v1/runs/([^/]+)/cancel", path)
        if method == "POST" and found and found.group(1) in self.runs:
            run = self.runs[found.group(1)]
            run["status"] = "cancelled"
            return 200, dict(run)
        found = re.fullmatch(r"/v1/runs/([^/]+)", path)
        if method == "GET" and found and found.group(1) in self.runs:
            run = dict(self.runs[found.group(1)])
            return 200, run

        return 404, {"detail": f"no scripted route for {method} {path}"}

    def _put_workspace(self, thread_id: str, body: Dict[str, Any]):
        status: Dict[str, Any] = {
            "thread_id": thread_id,
            "state": "ready",
            "created_at": NOW,
            "last_used_at": NOW,
            "expires_at": NOW + 86400,
            "session_live": False,
            "source_sha256": None,
            "repository": None,
            "branch": None,
            "base_commit": None,
        }
        files: Dict[str, bytes] = {}
        if "source_file_id" in body:
            if body["source_file_id"] not in self.left_files():
                return 404, {"detail": "File not found"}
            archive = self.uploads[body["source_file_id"]]
            with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as bundle:
                for member in bundle.getmembers():
                    handle = bundle.extractfile(member)
                    files[member.name] = handle.read() if handle else b""
        elif "repository" in body:
            status.update(
                repository=body["repository"],
                branch="projectdavid/" + body.get("branch", f"thread-{thread_id}"),
                base_commit="c0ffee" * 6 + "c0ff",
            )
        status.update(files=len(files), bytes=sum(len(v) for v in files.values()))
        self.workspaces[thread_id] = {"status": status, "files": files, "body": body}
        return 200, status

    def _pull_request(self, thread_id: str, body: Dict[str, Any]):
        """Core's route as the CLI meets it: one pull request per branch and base."""
        workspace = self.workspaces.get(thread_id)
        status = workspace["status"] if workspace else {}
        if not status.get("repository"):
            return 409, {
                "detail": "The thread's workspace was not cloned from a repository."
            }
        base = body.get("base") or "main"
        found = self.pulls.get(thread_id)
        if found is not None and found["base"] == base:
            return 200, dict(found, created=False)
        number = len(self.pulls) + 1
        host, name = status["repository"].split("/", 1)
        self.pulls[thread_id] = {
            "number": number,
            "url": f"https://{host}/{name}/pull/{number}",
            "head": status["branch"],
            "base": base,
            "draft": bool(body.get("draft")),
        }
        return 201, dict(self.pulls[thread_id], created=True)

    def _decide(self, action_id: str, body: Dict[str, Any]):
        """Core's decision route as a client meets it: once, while the call waits."""
        if action_id not in self.waiting and action_id not in self.decisions:
            return 404, {"detail": "Action not found."}
        if action_id not in self.waiting or set(body) != {"decision"}:
            return 409, {"detail": "This call does not wait for a decision."}
        if body["decision"] not in ("approve", "decline"):
            return 422, {"detail": "decision must be approve or decline"}
        decision = "approved" if body["decision"] == "approve" else "declined"
        self.waiting.discard(action_id)
        self.decisions[action_id] = decision
        return 200, {"action_id": action_id, "decision": decision}

    def _steer(self, run_id: str, body: Dict[str, Any]):
        """Core's steering route as a client meets it: a message for a Run that works."""
        run = self.runs.get(run_id)
        if run is None:
            return 404, {"detail": "Run not found."}
        if run["status"] in ("completed", "failed", "cancelled", "expired"):
            return 409, {
                "detail": "Only a coding Run that has not ended takes messages."
            }
        waiting = self.steering.setdefault(run_id, [])
        if len(waiting) >= 8:
            return 409, {
                "detail": "This Run has 8 messages waiting already: send more once it "
                "took them in."
            }
        message = {"id": self.new_id("steer"), "content": body["content"]}
        waiting.append(message)
        self.steered.append(body["content"])
        return 202, {"id": message["id"], "run_id": run_id, "waiting": len(waiting)}

    def _steering_frame(self, run_id: str, status: str) -> Optional[Dict[str, Any]]:
        """The frame that names the messages that wait, which leave the queue; None if none."""
        with self._lock:
            waiting = self.steering.pop(run_id, [])
            ids = [message["id"] for message in waiting]
            if status == "taken":
                self.taken.extend(ids)
        if not ids:
            return None
        return {
            "type": "coding_steering",
            "action_id": None,
            "status": status,
            "ids": ids,
        }

    def _until_steered(self, handler: BaseHTTPRequestHandler, count: int) -> None:
        ends = time.monotonic() + 10
        while len(self.steered) < count and time.monotonic() < ends:
            handler.wfile.write(b": keepalive\n\n")
            handler.wfile.flush()
            time.sleep(0.05)

    def _await_decision(
        self, handler: BaseHTTPRequestHandler, frame: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """Wait, with keepalives, for the decision on a call; the frames of its end."""
        action_id = frame["await"]
        ends = time.monotonic() + frame.get("seconds", 5)
        while True:
            with self._lock:
                decision = self.decisions.get(action_id)
                if decision is None and time.monotonic() >= ends:
                    self.waiting.discard(action_id)
                    decision = self.decisions[action_id] = "expired"
                    self.expired_calls.append(action_id)
            if decision is not None:
                return list(frame.get(decision, []))
            handler.wfile.write(b": keepalive\n\n")
            handler.wfile.flush()
            time.sleep(0.05)

    def _stream(self, handler: BaseHTTPRequestHandler, body: Dict[str, Any]) -> None:
        self.stream_requests.append(body)
        run = self.runs.get(body.get("run_id"))
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        self.stream_started.set()
        later = len(self.stream_requests) - 2
        script = (
            self.later_frames[later]
            if 0 <= later < len(self.later_frames)
            else self.frames
        )
        run_id = str(body.get("run_id"))
        try:
            pending = list(script)
            # What still waits when the Run ends is named as left, as Core does.
            pending.append({"left": True})
            while pending:
                frame = pending.pop(0)
                if "until_steered" in frame:
                    self._until_steered(handler, frame["until_steered"])
                    continue
                if "take" in frame or "left" in frame:
                    named = self._steering_frame(
                        run_id, "taken" if "take" in frame else "left"
                    )
                    if named is not None:
                        pending.insert(0, named)
                    continue
                if "stall" in frame:
                    ends = time.monotonic() + frame["stall"]
                    while time.monotonic() < ends:
                        handler.wfile.write(b": keepalive\n\n")
                        handler.wfile.flush()
                        time.sleep(0.05)
                    continue
                if "await" in frame:
                    pending[:0] = self._await_decision(handler, frame)
                    continue
                if frame.get("type") == "coding_approval":
                    with self._lock:
                        self.waiting.add(frame["action_id"])
                data = dict(frame, run_id=body.get("run_id"))
                handler.wfile.write(f"data: {json.dumps(data)}\n\n".encode("utf-8"))
                handler.wfile.flush()
            handler.wfile.write(b"data: [DONE]\n\n")
            handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.stream_closed.set()
            if run is not None:
                run["status"] = "cancelled"
            return
        if run is not None:
            run["status"] = self.run_status
            run["last_error"] = self.run_error

    def _handler(self):
        deployment = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def _serve(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                ctype = self.headers.get("Content-Type") or ""
                body: Any = None
                if ctype.startswith("application/json") and raw:
                    body = json.loads(raw)
                path = self.path.split("?", 1)[0]
                with deployment._lock:
                    deployment.requests.append((method, path, body))
                if method == "POST" and path == "/v1/completions":
                    refused = deployment.refusals.get(("POST", "/v1/completions"))
                    if not refused:
                        deployment._stream(self, body)
                        return
                with deployment._lock:
                    status, answer = deployment._route(method, path, body, raw, ctype)
                payload = json.dumps(answer).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self) -> None:  # noqa: N802 - the server's naming
                self._serve("GET")

            def do_POST(self) -> None:  # noqa: N802
                self._serve("POST")

            def do_PUT(self) -> None:  # noqa: N802
                self._serve("PUT")

            def do_DELETE(self) -> None:  # noqa: N802
                self._serve("DELETE")

        return Handler


def _multipart_file(ctype: str, raw: bytes) -> bytes:
    message = BytesParser(policy=email_policy).parsebytes(
        b"Content-Type: " + ctype.encode("latin-1") + b"\r\n\r\n" + raw
    )
    for part in message.iter_parts():
        if part.get_filename():
            return part.get_payload(decode=True)
    raise AssertionError("the upload carried no file")
