import ast
import asyncio
import codecs
import os
import re
import tempfile
import textwrap
import time
import traceback

from dotenv import load_dotenv
from fastapi import WebSocket
from sandbox.services import harvest
from sandbox.services.account_drain import activity
from sandbox.services.core_artifacts import create_workspace, upload_artifact
from sandbox.services.isolation import (
    HARDENED_LIMITS,
    IsolationConfigError,
    LaunchRequest,
    LimitExceeded,
    ResourceWatchdog,
    SandboxRuntime,
    build_child_env,
    create_runtime,
    is_unsafe,
    limit_words,
    remove_tree,
)
from sandbox.services.isolation import status as isolation_status
from sandbox.services.isolation import terminate_process
from sandbox.services.logging_service import LoggingUtility
from sandbox.services.run_workspaces import fingerprint, load_uploads, save_uploads

load_dotenv()


#: One Markdown fence around a program: its first line and its end.
_OPENING_FENCE = re.compile(r"\A\s*```[\w+.-]*[ \t]*\r?\n")
_CLOSING_FENCE = re.compile(r"[ \t]*(?:\r?\n[ \t]*)?```\s*\Z")
_TYPOGRAPHIC_QUOTES = str.maketrans(
    {"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"}
)


def strip_fence(code: str) -> str:
    """The program inside one Markdown fence around it, or ``code`` as it is."""
    opening = _OPENING_FENCE.match(code)
    if opening is None:
        return code
    return _CLOSING_FENCE.sub("", code[opening.end() :], count=1)


def _parses(code: str) -> bool:
    try:
        ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    return True


#: How much of the program's output is read at once.
READ_BYTES = 64 * 1024
#: A line longer than this is sent in pieces of this size. The client's limit is 1 MiB a
#: message, and a control character takes six bytes of it.
PIECE_BYTES = 128 * 1024
#: How long one message to the client is waited for outside the program's run, so that a client
#: that does not read holds nothing.
SEND_SECONDS = 10


async def say(send) -> None:
    """One message to the client, given up after ``SEND_SECONDS``."""
    await asyncio.wait_for(send, SEND_SECONDS)


class StreamingCodeExecutionHandler:
    def __init__(
        self,
        owner_id: str,
        *,
        run_id: str | None = None,
        framed_stdout: bool = False,
        artifact_upload_token: str | None = None,
        runtime: SandboxRuntime | None = None,
    ):
        self.logging_utility = LoggingUtility()
        self.active_processes = {}

        # ───────────────────────── DIRS ──────────────────────────
        self.root_dir = os.getcwd()
        self.owner_id = owner_id
        self.run_id = run_id
        self.framed_stdout = framed_stdout
        self.artifact_upload_token = artifact_upload_token
        if artifact_upload_token is not None and (run_id is None or not framed_stdout):
            raise ValueError("Scoped artifact upload requires a framed Run execution.")
        self.generated_files_dir = create_workspace(
            os.path.join(self.root_dir, "account_executions"), owner_id, run_id=run_id
        )
        self.mpl_cache_dir = os.path.abspath(os.path.join(self.root_dir, "mpl_cache"))

        os.makedirs(self.generated_files_dir, exist_ok=True)
        os.makedirs(self.mpl_cache_dir, exist_ok=True)

        os.environ["MPLCONFIGDIR"] = self.mpl_cache_dir
        self.last_executed_script_path = None

        # ───────────────────────── ISOLATION ─────────────────────
        # The runtime decides how untrusted code is confined. gVisor is the
        # default; SANDBOX_RUNTIME selects another (see isolation/selection.py).
        # A configuration the sandbox refuses leaves no runtime at all: the
        # execution is then refused in fixed words and nothing is started.
        try:
            self.runtime = runtime if runtime is not None else create_runtime()
        except IsolationConfigError as error:
            self.logging_utility.error(
                "Sandbox runtime configuration is invalid: %s", error
            )
            self.runtime = None
        self.limits = (
            self.runtime.limits if self.runtime is not None else HARDENED_LIMITS
        )

        # Standard imports provided to every script
        self.required_imports = (
            "import asyncio\n"
            "import math\n"
            "import time\n"
            "import os\n"
            "from datetime import datetime\n"
        )

    def normalize_code(self, code: str) -> str:
        """The program that runs: the program that was sent (spec 013 FR-017).

        Only a Markdown fence around it is taken away. A program that does not parse as it was
        sent is repaired where a model most often breaks one, a block indented as a whole or
        typographic quotes, and only if the repaired program parses. No character of a program
        that parses is changed; the standard imports are added above it.
        """
        code = strip_fence(code)
        if not _parses(code):
            dedented = textwrap.dedent(code)
            for repaired in (dedented, dedented.translate(_TYPOGRAPHIC_QUOTES)):
                if _parses(repaired):
                    code = repaired
                    break
        return self._with_imports(code)

    def _with_imports(self, code: str) -> str:
        """``code`` below the standard imports. A docstring and ``from __future__`` imports must
        stay first in a program, so the imports follow them. A program that does not parse is
        left alone: it is refused, with the line numbers of its own text."""
        try:
            body = ast.parse(code).body
        except (SyntaxError, ValueError):
            return code
        first = 0
        for position, node in enumerate(body):
            docstring = (
                position == 0
                and isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            )
            future = isinstance(node, ast.ImportFrom) and node.module == "__future__"
            if not (docstring or future):
                break
            first = node.end_lineno
        lines = code.splitlines(keepends=True)
        head, rest = "".join(lines[:first]), "".join(lines[first:])
        if head and not head.endswith("\n"):
            head += "\n"
        return head + self.required_imports + "\n" + rest

    async def execute_code_streaming(
        self, websocket: WebSocket, code: str, user_id: str
    ) -> None:
        tmp_path = None
        proc = None
        launched = None
        try:
            if user_id != self.owner_id:
                raise ValueError("Sandbox execution owner mismatch.")
            full_code = self.normalize_code(code)

            # Syntax Check before execution
            try:
                ast.parse(full_code)
            except SyntaxError as e:
                error_msg = traceback.format_exception_only(type(e), e)
                # Send the raw error so the LLM knows exactly which line failed
                await say(
                    websocket.send_json(
                        {
                            "error": "Syntax Error during validation:\n"
                            + "".join(error_msg)
                        }
                    )
                )
                return

            if not self._validate_code_security(full_code):
                await say(
                    websocket.send_json(
                        {
                            "error": "Security violation: Forbidden import or command "
                            "detected."
                        }
                    )
                )
                return

            execution_id = f"{user_id}-{int(time.time() * 1000)}"

            # Create temp file in the generated_files directory
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                suffix=".py",
                delete=False,
                dir=self.generated_files_dir,
            ) as tmp:
                tmp.write(full_code)
                tmp_path = tmp.name

            self.last_executed_script_path = tmp_path

            state = isolation_status()
            if self.runtime is None or state.get("state") == "failed":
                await say(
                    websocket.send_json(
                        {
                            "error": "Execution sandbox unavailable. Contact the operator."
                        }
                    )
                )
                return

            if is_unsafe(self.runtime):
                self.logging_utility.warning(
                    "UNSAFE SANDBOX: generated code is running in the %s runtime, "
                    "which does not separate tenants or hide the host.",
                    self.runtime.name,
                )

            # Generated Python must not inherit the Sandbox service credentials.
            child_env = build_child_env(os.environ)
            launched = await self.runtime.launch(
                LaunchRequest(
                    workspace=self.generated_files_dir,
                    script=tmp_path,
                    env=child_env,
                    limits=self.limits,
                )
            )
            proc = launched.process
            activity.register_process(user_id, proc)
            self.active_processes[execution_id] = proc

            watchdog = None
            if launched.accounting_pid is not None:
                watchdog = ResourceWatchdog(
                    pid=launched.accounting_pid,
                    memory_bytes=self.limits.memory_bytes,
                    workspace=self.generated_files_dir,
                    workspace_bytes=self.limits.workspace_bytes,
                    on_violation=lambda _violation: terminate_process(proc),
                )
                watchdog.start()
            try:
                exit_code = await self._stream_process_output(
                    proc, websocket, execution_id
                )
            finally:
                if watchdog is not None:
                    await watchdog.stop()
            if watchdog is not None and watchdog.violation is not None:
                raise watchdog.violation
            if exit_code != 0:
                raise RuntimeError(f"Python execution exited with status {exit_code}.")

            # Upload files
            uploaded_files, failed_files, left = await self._upload_generated_files(
                user_id=user_id
            )
            if failed_files:
                await say(
                    websocket.send_json(
                        {"error": "Artifact upload failed: " + ", ".join(failed_files)}
                    )
                )
            if left:
                words = harvest.not_returned(left) + "\n"
                await say(
                    websocket.send_json({"type": "stdout", "content": words})
                    if self.framed_stdout
                    else websocket.send_text(words)
                )

            await say(
                websocket.send_json(
                    {
                        "status": "complete",
                        "execution_id": execution_id,
                        "uploaded_files": uploaded_files,
                    }
                )
            )
        except LimitExceeded as exceeded:
            self.logging_utility.warning(
                "Execution stopped by limit: %s", exceeded.limit
            )
            # Stop the program first: the client may take its time to read why.
            if proc is not None and proc.returncode is None:
                terminate_process(proc)
            try:
                await say(
                    websocket.send_json(
                        {"error": limit_words(exceeded.limit, exceeded.value)}
                    )
                )
            except Exception:
                pass
        except Exception as e:
            self.logging_utility.error("Execution failed: %s", e, exc_info=True)
            try:
                await say(
                    websocket.send_json(
                        {"error": "System Error: the execution failed unexpectedly."}
                    )
                )
            except Exception:
                pass
        finally:
            # Reap the process before unlocking or disposing its workspace.
            if proc is not None and proc.returncode is None:
                terminate_process(proc)
                try:
                    await asyncio.wait_for(proc.communicate(), timeout=10)
                except (asyncio.TimeoutError, OSError):
                    self.logging_utility.warning("Sandbox process did not exit.")
            if launched is not None and launched.cleanup is not None:
                try:
                    await launched.cleanup()
                except Exception:
                    self.logging_utility.warning("Sandbox runtime cleanup failed.")
            # Cleanup
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            self.last_executed_script_path = None
            if self.run_id is None:
                if not remove_tree(self.generated_files_dir):
                    self.logging_utility.warning(
                        "Sandbox workspace removal incomplete: %s",
                        self.generated_files_dir,
                    )
            else:
                os.utime(
                    os.path.dirname(self.generated_files_dir),
                    None,
                    follow_symlinks=False,
                )
            try:
                await say(websocket.close())
            except Exception:
                pass

    async def _stream_process_output(
        self, proc, websocket: WebSocket, execution_id: str
    ) -> int:
        """Forward what the program prints, a line at a time, until it ends. The wall-time
        limit ends it whatever it prints, however quiet it is, and whatever the client reads.
        """
        limits = getattr(self, "limits", None)
        wall = limits.wall_seconds if limits is not None else None
        cap = limits.output_bytes if limits is not None else None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wall if wall is not None else None
        sent = 0
        pending = b""
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

        async def within(awaitable):
            if deadline is None:
                return await awaitable
            try:
                return await asyncio.wait_for(
                    awaitable, timeout=max(deadline - loop.time(), 0.001)
                )
            except asyncio.TimeoutError as exc:
                raise LimitExceeded("wall_seconds", wall) from exc

        async def forward(piece: bytes, final: bool = False) -> None:
            content = decoder.decode(piece, final)
            if not content:
                return
            if self.framed_stdout:
                await within(
                    websocket.send_json({"type": "stdout", "content": content})
                )
            else:
                await within(websocket.send_text(content))

        try:
            while True:
                if deadline is not None and loop.time() >= deadline:
                    raise LimitExceeded("wall_seconds", wall)
                data = await within(proc.stdout.read(READ_BYTES))
                if not data:
                    break
                over = cap is not None and sent + len(data) > cap
                if over:
                    data = data[: cap - sent]
                sent += len(data)
                pending += data
                while True:
                    end = pending.find(b"\n")
                    if 0 <= end < PIECE_BYTES:
                        piece, pending = pending[: end + 1], pending[end + 1 :]
                    elif len(pending) >= PIECE_BYTES and not over:
                        piece, pending = pending[:PIECE_BYTES], pending[PIECE_BYTES:]
                    else:
                        break
                    await forward(piece)
                if over:
                    raise LimitExceeded("output_bytes", cap)
            await forward(pending, final=True)

            exit_code = await within(proc.wait())
            await within(
                websocket.send_json(
                    {
                        "status": "process_complete",
                        "exit_code": exit_code,
                        "execution_id": execution_id,
                    }
                )
            )
            return exit_code
        finally:
            self.active_processes.pop(execution_id, None)

    def _validate_code_security(self, code: str) -> bool:
        # Regex to catch malicious intent
        blocked = [
            r"(__import__|exec|eval|input)\s*\(",
            r"(subprocess|os|sys)\.(system|popen|run|spawn|exec)",
            r"shutil\.(rmtree|move)",  # Prevent deleting system files
            r"asyncio\.(create_subprocess|run_in_executor)",
            r"import\s+(sys|ctypes)",  # Allow os, but block sys/ctypes
        ]
        return not any(re.search(p, code) for p in blocked)

    async def _upload_generated_files(self, user_id: str) -> tuple[list, list, list]:
        """The uploaded artifacts, the names whose upload failed and what was not returned."""
        uploaded_files = []
        failed_files = []
        persistent = self.run_id is not None
        previous = load_uploads(self.generated_files_dir) if persistent else {}
        current = {}
        returned = 0

        found, left = harvest.outputs(
            self.generated_files_dir,
            skip={self.last_executed_script_path},
            noise=self.runtime.workspace_noise,
        )
        for filename, path in found:
            try:
                digest = fingerprint(path) if persistent else None
                if persistent and previous.get(filename) == digest:
                    current[filename] = digest
                    continue
                if returned >= harvest.MAX_FILES:
                    left.append((filename, harvest.TOO_MANY.format(harvest.MAX_FILES)))
                    continue
                returned += 1
                if self.artifact_upload_token is not None:
                    artifact = await upload_artifact(
                        user_id, filename, path, upload_token=self.artifact_upload_token
                    )
                else:
                    artifact = await upload_artifact(user_id, filename, path)
                if (
                    not isinstance(artifact, dict)
                    or not isinstance(artifact.get("id"), str)
                    or not artifact["id"]
                    or not isinstance(artifact.get("filename"), str)
                    or not artifact["filename"]
                ):
                    raise RuntimeError("Invalid artifact upload response.")
                uploaded_files.append(artifact)
                if persistent:
                    current[filename] = digest
            except Exception:
                failed_files.append(filename)
                self.logging_utility.warning(
                    "Sandbox artifact upload failed: %s", filename
                )

        if persistent:
            # Only successful uploads are recorded; failures retry next call.
            save_uploads(self.generated_files_dir, current)

        return uploaded_files, failed_files, left
