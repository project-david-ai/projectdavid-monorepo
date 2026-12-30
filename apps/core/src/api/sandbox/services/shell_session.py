# src/api/sandbox/services/shell_session.py
"""The computer shell: one shell per room, run by the isolation runtime of generated code.

A model's shell commands reach this service through Core, one WebSocket per tool call. The
session starts one shell for the call, through the same runtime seam as the Code Interpreter
(``sandbox.services.isolation``): gVisor by default, where the shell has its own kernel, no
network, none of the service's credentials and no view of the host or of another tenant's
files (INV-SBX-10). Whatever the runtime, the shell inherits only the allowlisted environment,
never the service's own. A runtime that the start-up check found unusable, or a configuration
it refused, refuses the session in fixed words, and so does a request for an elevated shell:
there is no fallback to a shell outside the sandbox.

There is no terminal. Each command is written to the shell's standard input as an ``eval`` of
its text, with nothing to read on its own standard input, followed by a sentinel that marks its
end; the output of the shell and of everything it starts is read from its standard output. A
syntax error in one command therefore ends that command and not the shell, and a command that
reads its input gets an end of file instead of the next command. The shell's working directory
and variables last for the session.

Files that the commands leave in the session's workspace are uploaded as the owner's when the
assistant asks for them, when the session has been idle too long and when it ends; then the
workspace is removed.
"""

import asyncio
import base64
import codecs
import json
import logging
import mimetypes
import os
import uuid
from typing import Mapping, Optional

from fastapi import WebSocket, WebSocketDisconnect
from sandbox.services import harvest
from sandbox.services.account_drain import activity
from sandbox.services.core_artifacts import create_workspace, upload_artifact
from sandbox.services.isolation import (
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
from sandbox.services.room_manager import SEND_SECONDS, RoomManager

logger = logging.getLogger("shell_session")

# ── Configuration ──────────────────────────────────────────────────────────────

# How long (seconds) a session may sit completely idle before auto-cleanup. A command that
# is still running when it expires is stopped with the session.
IDLE_TIMEOUT_SECONDS = 300  # 5 minutes

# Base directory for per-session workspaces: /app/sessions/{owner_hash}/{execution dir}.
SESSIONS_BASE_DIR = "/app/sessions"

# Files larger than this are skipped during harvest to avoid flooding the
# file server with accidental bulk data.
MAX_HARVEST_FILE_SIZE_MB = 50

READ_CHUNK_BYTES = 4096

# What a client reads when it gets no shell or loses it. Fixed words: never the text of a
# failure, a path or a configuration value.
UNAVAILABLE = "Computer shell unavailable. Contact the operator."
NOT_ELEVATED = "Elevated computer shells are not available."
ENDED = "The shell ended."


def shell_environment(environ: Mapping[str, str], workspace: str) -> dict[str, str]:
    """What the shell inherits: the allowlist of generated code, at home in its workspace.

    gVisor gives its guest an environment of its own on top of this one; the two runtimes for
    local development start the shell with exactly this.
    """
    env = build_child_env(environ)
    env["HOME"] = workspace
    return env


def command_line(command: str, sentinel: str) -> str:
    """One line of shell input that runs ``command`` and then prints ``sentinel``.

    The text travels as base64, so no quote, newline or here-document in it can end the line
    early or run before ``eval`` parses it; ``eval`` keeps a syntax error inside the command, and
    the command reads an empty input instead of the shell's next line.
    """
    payload = base64.b64encode(command.encode("utf-8")).decode("ascii")
    return (
        f"eval \"$(printf '%s' '{payload}' | base64 -d)\" </dev/null; "
        f"echo '{sentinel}'\n"
    )


# ── Main session class ─────────────────────────────────────────────────────────


class PersistentShellSession:
    """One shell per room (thread_id), started in the sandbox runtime for one connection.

    The session registers with the RoomManager, so a second connection to the room tears the
    first shell down instead of running two. It ends when the client disconnects, when the shell
    exits, when a limit stops it or when it has been idle for IDLE_TIMEOUT_SECONDS; whichever way
    it ends, the shell and everything it started are killed, the runtime's own state is cleaned
    up and the workspace is removed after a final harvest.
    """

    def __init__(
        self,
        websocket: WebSocket,
        room: str,
        room_manager: RoomManager,
        elevated: bool = False,
        *,
        owner_id: str,
        runtime: SandboxRuntime | None = None,
    ):
        self.websocket = websocket
        self.room = room
        self.room_manager = room_manager
        self.elevated = elevated
        self.owner_id = owner_id

        self.process = None
        self.launched = None
        self.alive = True
        self.violation: Optional[LimitExceeded] = None

        # Per-session working / output directory
        self.session_dir = create_workspace(SESSIONS_BASE_DIR, owner_id)

        # The runtime decides how the shell is confined, as for generated code. A
        # configuration the sandbox refuses leaves no runtime, and the session is refused.
        try:
            self.runtime = runtime if runtime is not None else create_runtime()
        except IsolationConfigError as error:
            logger.error("Sandbox runtime configuration is invalid: %s", error)
            self.runtime = None

        # Per-command sentinel state
        self._current_sentinel: Optional[str] = None
        self._read_buffer = ""
        self._skip_newline = False
        self._command_bytes = 0
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

        self._idle_timer: Optional[asyncio.TimerHandle] = None
        #: Ends a command that runs longer than the wall-time limit.
        self._command_timer: Optional[asyncio.TimerHandle] = None
        self._reader: Optional[asyncio.Task] = None
        self._watchdog: Optional[ResourceWatchdog] = None
        self._cleaned = False

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def _refusal(self) -> Optional[str]:
        """Why this session gets no shell, in fixed words, or None."""
        if self.elevated:
            return NOT_ELEVATED
        if self.runtime is None or isolation_status().get("state") == "failed":
            return UNAVAILABLE
        return None

    def _spawn(self, coroutine) -> asyncio.Task:
        """A background task of this session, counted as its owner's work."""
        return activity.create_task(coroutine, owner_id=self.owner_id)

    async def _send(self, message: dict) -> None:
        """One message to the room. The output is read only as fast as the room takes it, and
        a shell whose own client stopped reading ends."""
        await self.room_manager.broadcast(self.room, message)
        if self.alive and not self.room_manager.holds(self.room, self.websocket):
            self.alive = False
            if self.process is not None and self.process.returncode is None:
                terminate_process(self.process)

    async def _tell(self, words: str, *, complete: bool = True) -> None:
        """Tell the client ``words`` and, with ``complete``, end its current command, so it
        never waits forever."""
        await self._send(
            {"type": "shell_error", "thread_id": self.room, "content": words}
        )
        if complete:
            await self._send({"type": "command_complete", "thread_id": self.room})

    async def start(self) -> None:
        await self.room_manager.connect(self.room, self.websocket, self.owner_id)
        await self.room_manager.register_session(self.room, self)

        try:
            refusal = self._refusal()
            if refusal is not None:
                logger.warning("Computer shell refused for room %s.", self.room)
                await self._tell(refusal)
                return

            if is_unsafe(self.runtime):
                logger.warning(
                    "UNSAFE SANDBOX: the computer shell is running in the %s runtime, "
                    "which does not separate tenants or hide the host.",
                    self.runtime.name,
                )

            self._reset_idle_timer()
            self.launched = await self.runtime.launch(
                LaunchRequest(
                    workspace=self.session_dir,
                    script="",
                    env=shell_environment(os.environ, self.session_dir),
                    limits=self.runtime.limits,
                    # A field of the request, not a subprocess argument (bandit B604).
                    shell=True,  # nosec B604
                )
            )
            self.process = self.launched.process
            activity.register_process(self.owner_id, self.process)
            logger.info(
                "Shell started for room %s in the %s runtime.",
                self.room,
                self.launched.runtime,
            )
            if self.launched.accounting_pid is not None:
                self._watchdog = ResourceWatchdog(
                    pid=self.launched.accounting_pid,
                    memory_bytes=self.runtime.limits.memory_bytes,
                    workspace=self.session_dir,
                    workspace_bytes=self.runtime.limits.workspace_bytes,
                    on_violation=self._stop,
                )
                self._watchdog.start()
            self._reader = asyncio.create_task(self._read_output())

            await self._message_loop()

        except WebSocketDisconnect:
            logger.info("Client disconnected from room %s", self.room)
        except Exception as exc:
            logger.error(
                "Unexpected error in shell session for room %s: %s", self.room, exc
            )
            try:
                await self._tell(UNAVAILABLE)
            except Exception:
                pass
        finally:
            await self.cleanup()

    async def _message_loop(self) -> None:
        while self.alive:
            raw = await self.websocket.receive_text()

            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                continue

            action = message.get("action")

            if action == "shell_command":
                self._reset_idle_timer()
                await self.send_command(message.get("command", ""))

            elif action == "ping":
                await self.websocket.send_json({"type": "pong"})

            elif action == "harvest_files":
                # Explicit mid-session harvest requested by the assistant.
                # Does NOT terminate the session — the shell stays alive.
                self._reset_idle_timer()

                await self._harvest_and_upload_files(
                    context="explicit_harvest",
                    wipe_after=True,
                )

                # Broadcast command_complete so the SDK knows the harvest is done.
                await self._send({"type": "command_complete", "thread_id": self.room})

            elif action == "disconnect":
                break

            else:
                await self.websocket.send_json(
                    {"type": "error", "content": f"Unknown action: {action}"}
                )

    # ── Output reader ──────────────────────────────────────────────────────────

    async def _read_output(self) -> None:
        """Read the shell's output until it ends, then end a command that was running.

        The output is limited from each command on, whether the command still runs or not:
        what a background process prints afterwards counts too. Once a limit has stopped the
        shell, the rest of what is in the pipe is read and dropped, so the pipe reaches its end
        and nothing of the shell is left open.
        """
        stdout = self.process.stdout
        try:
            while True:
                data = await stdout.read(READ_CHUNK_BYTES)
                if not data:
                    break
                if self.violation is not None:
                    continue
                cap = self.runtime.limits.output_bytes
                over = cap is not None and self._command_bytes + len(data) > cap
                if over:
                    data = data[: cap - self._command_bytes]
                self._command_bytes += len(data)
                await self._on_output(self._decoder.decode(data))
                if over:
                    self._stop(LimitExceeded("output_bytes", cap))
        except (OSError, ValueError):
            pass
        finally:
            self.alive = False
            self._stop_command_timer()
            pending = self._current_sentinel is not None
            self._current_sentinel = None
            self._read_buffer = ""
            if self.violation is not None:
                words = limit_words(self.violation.limit, self.violation.value)
            else:
                words = ENDED
            if pending or self.violation is not None:
                try:
                    await self._tell(words, complete=pending)
                except Exception:
                    pass

    def _stop(self, violation: LimitExceeded) -> None:
        """A limit stopped the shell: kill it with everything it started."""
        if self.violation is None:
            self.violation = violation
            logger.warning("Computer shell stopped by limit: %s", violation.limit)
        if self.process is not None and self.process.returncode is None:
            terminate_process(self.process)

    def _start_command_timer(self) -> None:
        self._stop_command_timer()
        wall = self.runtime.limits.wall_seconds
        if wall is not None:
            self._command_timer = asyncio.get_running_loop().call_later(
                wall, self._stop, LimitExceeded("wall_seconds", wall)
            )

    def _stop_command_timer(self) -> None:
        if self._command_timer is not None:
            self._command_timer.cancel()
            self._command_timer = None

    async def _on_output(self, chunk: str) -> None:
        """Forward output to the room and end the command when its sentinel arrives."""
        if self._skip_newline and chunk:
            self._skip_newline = False
            if chunk.startswith("\n"):
                chunk = chunk[1:]
        self._read_buffer += chunk

        sentinel = self._current_sentinel
        completion_detected = False

        if sentinel and sentinel in self._read_buffer:
            completion_detected = True
            before, _, after = self._read_buffer.partition(sentinel)
            # The newline that ends the sentinel's own line is not the command's output; when
            # it has not been read yet, it is the first thing the next read brings.
            if after.startswith("\n"):
                after = after[1:]
            elif not after:
                self._skip_newline = True
            self._read_buffer = before + after
            self._current_sentinel = None
            self._stop_command_timer()

        # Hold back enough chars that a split sentinel can be detected on the next read.
        if sentinel and not completion_detected:
            safe_len = max(0, len(self._read_buffer) - len(sentinel))
            to_send, self._read_buffer = (
                self._read_buffer[:safe_len],
                self._read_buffer[safe_len:],
            )
        else:
            to_send, self._read_buffer = self._read_buffer, ""

        if to_send:
            await self._send(
                {"type": "shell_output", "thread_id": self.room, "content": to_send}
            )

        if completion_detected:
            logger.info("Command completion detected in room %s", self.room)
            await self._send({"type": "command_complete", "thread_id": self.room})

    # ── Command dispatch ───────────────────────────────────────────────────────

    async def send_command(self, cmd: str) -> None:
        """
        Writes one command to the shell with a unique sentinel, so we know exactly when it
        finishes, then echoes the clean command to the room so the UI looks natural.
        """
        if not (self.process is not None and self.alive):
            await self._tell(ENDED)
            return

        sentinel = f"###CMD_DONE_{uuid.uuid4().hex}###"

        # Visual echo: show the clean command in the terminal
        await self._send(
            {"type": "shell_output", "thread_id": self.room, "content": f"{cmd}\r\n"}
        )
        if not (self.process is not None and self.alive):
            await self._tell(ENDED)
            return
        self._current_sentinel = sentinel
        self._command_bytes = 0
        self._start_command_timer()

        try:
            self.process.stdin.write(command_line(cmd, sentinel).encode("utf-8"))
            await self.process.stdin.drain()
        except (OSError, RuntimeError, AttributeError) as exc:
            logger.error("Failed to write to the shell in room %s: %s", self.room, exc)
            self.alive = False
            if self._current_sentinel is not None:
                self._current_sentinel = None
                self._stop_command_timer()
                await self._tell(ENDED)

    # ── File harvest ───────────────────────────────────────────────────────────

    async def _harvest_and_upload_files(
        self,
        context: str = "session_end",
        wipe_after: bool = True,
    ) -> None:
        """
        Scans the session directory for regular files, uploads each to the
        ProjectDavid file server, and broadcasts a computer_file event per file
        so the frontend can render a download link.

        Mirrors the code_interpreter _upload_generated_files pattern, adapted for
        the persistent shell context.

        Parameters
        ──────────
        context
            Label included in log lines and the broadcast event so the
            frontend can distinguish mid-session harvests from final ones.
            Values: "explicit_harvest" | "idle_timeout" | "session_end"

        wipe_after
            Delete successfully uploaded files after upload.  Always True in
            normal operation; False only for debugging.
        """
        # Only harvest files from this execution; never the historical shared directory.
        noise = self.runtime.workspace_noise if self.runtime is not None else ()
        found, left = harvest.outputs(self.session_dir, noise=noise)

        candidates: list[tuple[str, str]] = []
        for fname, fpath in found:
            try:
                size = os.path.getsize(fpath)
            except OSError:
                left.append((fname, harvest.NOT_A_FILE))
                continue
            if size > MAX_HARVEST_FILE_SIZE_MB * 1024 * 1024:
                left.append((fname, harvest.TOO_LARGE.format(MAX_HARVEST_FILE_SIZE_MB)))
            elif len(candidates) >= harvest.MAX_FILES:
                left.append((fname, harvest.TOO_MANY.format(harvest.MAX_FILES)))
            else:
                candidates.append((fname, fpath))

        logger.info(
            "Harvest [%s] room=%s: uploading %d file(s).",
            context,
            self.room,
            len(candidates),
        )
        slots = asyncio.Semaphore(harvest.UPLOADS_AT_ONCE)

        async def _upload_one(fname: str, fpath: str) -> Optional[dict]:
            async with slots:
                try:
                    result = await upload_artifact(self.owner_id, fname, fpath)
                    return {
                        "filename": fname,
                        "id": result["id"],
                        "url": result["url"],
                        "mime_type": mimetypes.guess_type(fname)[0]
                        or "application/octet-stream",
                    }
                except Exception as failure:
                    # The client is told which file it was, and the log is not (INV-RUN-11).
                    logger.warning(
                        "Harvest [%s] room=%s: an upload failed (%s).",
                        context,
                        self.room,
                        type(failure).__name__,
                    )
                    return None

        results = await asyncio.gather(
            *[_upload_one(fn, fp) for fn, fp in candidates],
            return_exceptions=True,
        )

        uploaded_paths: list[str] = []
        for (fname, fpath), res in zip(candidates, results):
            if not isinstance(res, dict) or not res:
                left.append((fname, harvest.FAILED))
                continue

            uploaded_paths.append(fpath)

            # Broadcast a download-link event.
            # Shape mirrors code_interpreter_file so the frontend renderer
            # handles it without new code on that side.
            await self._send(
                {
                    "type": "computer_file",
                    "context": context,
                    "thread_id": self.room,
                    "filename": res["filename"],
                    "file_id": res["id"],
                    "url": res["url"],
                    "mime_type": res["mime_type"],
                }
            )

        # Nothing disappears with the workspace without a word.
        if left:
            await self._send(
                {
                    "type": "shell_output",
                    "thread_id": self.room,
                    "content": harvest.not_returned(left) + "\r\n",
                }
            )

        logger.info(
            "Harvest [%s] room=%s: %d/%d file(s) uploaded.",
            context,
            self.room,
            len(uploaded_paths),
            len(candidates),
        )

        if wipe_after:
            for fpath in uploaded_paths:
                try:
                    # We only delete the specific files we successfully uploaded!
                    os.remove(fpath)
                except Exception:
                    pass

    # ── Idle timeout ───────────────────────────────────────────────────────────

    def _reset_idle_timer(self) -> None:
        if self._idle_timer:
            self._idle_timer.cancel()
        loop = asyncio.get_event_loop()
        self._idle_timer = loop.call_later(IDLE_TIMEOUT_SECONDS, self._on_idle_timeout)

    def _on_idle_timeout(self) -> None:
        logger.info(
            "Room %s idle for %ss — harvesting files and cleaning up.",
            self.room,
            IDLE_TIMEOUT_SECONDS,
        )
        self._spawn(self._idle_cleanup())

    async def _idle_cleanup(self) -> None:
        """Tear down, with the harvest labelled for the idle timeout. The shell is stopped
        before its files are read, so nothing writes while they are."""
        await self.cleanup(context="idle_timeout")

    # ── Cleanup ────────────────────────────────────────────────────────────────

    async def cleanup(self, context: str = "session_end") -> None:
        """
        Kills the shell with everything it started, cleans up the runtime's own state,
        harvests the session's files (labelled ``context``), removes the session directory
        and disconnects the WebSocket. Runs once.
        """
        if self._cleaned:
            return  # already cleaned up
        self._cleaned = True

        self.alive = False

        if self._idle_timer:
            self._idle_timer.cancel()
            self._idle_timer = None
        self._stop_command_timer()

        # Stop the shell before its files are harvested, so nothing writes while they are.
        process, self.process = self.process, None
        if process is not None:
            if process.returncode is None:
                terminate_process(process)
            # The shell's input pipe is the one end the shell never closes itself.
            if getattr(process, "stdin", None) is not None:
                process.stdin.close()
            try:
                await asyncio.wait_for(process.wait(), timeout=10)
            except (asyncio.TimeoutError, OSError):
                logger.warning("Shell process did not exit in room %s.", self.room)

        if self._watchdog is not None:
            await self._watchdog.stop()
            self._watchdog = None

        reader, self._reader = self._reader, None
        if reader is not None and reader is not asyncio.current_task():
            try:
                await asyncio.wait_for(reader, timeout=10)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):
                reader.cancel()

        launched, self.launched = self.launched, None
        if launched is not None and launched.cleanup is not None:
            try:
                await launched.cleanup()
            except Exception:
                logger.warning("Sandbox runtime cleanup failed for room %s.", self.room)

        # The shell is gone: nothing writes while its files are read.
        try:
            await self._harvest_and_upload_files(context=context, wipe_after=True)
        except Exception:
            logger.warning("Final harvest failed for room %s.", self.room)

        # Remove the session directory entirely, whatever the commands left in it.
        if not remove_tree(self.session_dir):
            logger.warning(
                "Session directory removal incomplete; left for periodic sweep."
            )

        try:
            await self.room_manager.unregister_session(self.room, self)
            await self.room_manager.disconnect(self.room, self.websocket)
            await asyncio.wait_for(self.websocket.close(), SEND_SECONDS)
        except Exception:
            pass

        logger.info("Session fully cleaned up for room %s", self.room)
