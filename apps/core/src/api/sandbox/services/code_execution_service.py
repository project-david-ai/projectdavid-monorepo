import ast
import asyncio
import os
import re
import shutil
import tempfile
import textwrap
import time
import traceback

from dotenv import load_dotenv
from fastapi import WebSocket
from sandbox.services.core_artifacts import create_workspace, upload_artifact
from sandbox.services.logging_service import LoggingUtility
from sandbox.services.run_workspaces import fingerprint, load_uploads, save_uploads

load_dotenv()


class StreamingCodeExecutionHandler:
    def __init__(
        self,
        owner_id: str,
        *,
        run_id: str | None = None,
        framed_stdout: bool = False,
        artifact_upload_token: str | None = None,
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

        # ───────────────────────── FIREJAIL ──────────────────────
        disable_firejail = os.getenv("DISABLE_FIREJAIL", "false").lower() == "true"
        self.security_profile = {
            "firejail_args": (
                []
                if os.name == "nt" or disable_firejail
                else [
                    f"--private={self.generated_files_dir}",
                    "--noprofile",
                    "--nogroups",
                    "--nosound",
                    "--notv",
                    "--seccomp",
                    "--caps.drop=all",
                    "--net",
                    "--env=PYTHONPATH",
                ]
            )
        }

        # Standard imports provided to every script
        self.required_imports = (
            "import asyncio\n"
            "import math\n"
            "import time\n"
            "import os\n"
            "from datetime import datetime\n"
        )

    def normalize_code(self, code: str) -> str:
        """
        Cleans and normalizes code.
        REMOVED: aggressive manual indentation rebuilding (caused syntax errors).
        ADDED: Markdown stripping and smart-quote fixing.
        """
        # 1. Strip Markdown code blocks
        code = re.sub(r"^```python\s*", "", code, flags=re.MULTILINE | re.IGNORECASE)
        code = re.sub(r"^```\s*", "", code, flags=re.MULTILINE)
        code = re.sub(r"```$", "", code, flags=re.MULTILINE)

        # 2. Fix Smart Quotes and Math symbols
        replacements = {
            "\u201c": '"',
            "\u201d": '"',
            "\u2018": "'",
            "\u2019": "'",
            "\u00b2": "**2",
            "^": "**",
            "\u21d2": "->",
            "\u00d7": "*",
            "\u00f7": "/",
        }
        for k, v in replacements.items():
            code = code.replace(k, v)

        # 3. Remove non-printable characters (except newlines/tabs)
        code = re.sub(r"[^\x00-\x7F]+", "", code)

        # 4. Dedent (Fixes indentation if the LLM tabbed the whole block)
        code = textwrap.dedent(code).strip()

        # 5. Check if it's a single expression (e.g., "1+1") and wrap in print
        if "\n" not in code and not code.startswith("print"):
            # Simple heuristic: if it looks like a function call or math
            if re.match(r"^[\w\.]+\s*\(.*\)\s*$", code) or re.search(r"[+\-*/]", code):
                try:
                    ast.parse(code)  # Check if valid
                    code = f"print({code})"
                except SyntaxError:
                    pass

        return self.required_imports + "\n" + code

    async def execute_code_streaming(
        self, websocket: WebSocket, code: str, user_id: str
    ) -> None:
        tmp_path = None
        proc = None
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
                await websocket.send_json(
                    {"error": f"Syntax Error during validation:\n{''.join(error_msg)}"}
                )
                return

            if not self._validate_code_security(full_code):
                await websocket.send_json(
                    {
                        "error": "Security violation: Forbidden import or command detected."
                    }
                )
                return

            execution_id = f"{user_id}-{int(time.time() * 1000)}"

            # Create temp file in the generated_files directory
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".py", delete=False, dir=self.generated_files_dir
            ) as tmp:
                tmp.write(full_code)
                tmp_path = tmp.name

            self.last_executed_script_path = tmp_path

            cmd = (
                ["python3", "-u", tmp_path]
                if (os.name == "nt" or os.getenv("DISABLE_FIREJAIL") == "true")
                else [
                    "firejail",
                    *self.security_profile["firejail_args"],
                    "python3",
                    "-u",
                    tmp_path,
                ]
            )

            # Generated Python must not inherit the Sandbox service credentials.
            child_env = {
                key: value
                for key, value in os.environ.items()
                if key
                in {
                    "PATH",
                    "HOME",
                    "USER",
                    "LOGNAME",
                    "LANG",
                    "PYTHONPATH",
                    "MPLCONFIGDIR",
                    "LD_LIBRARY_PATH",
                    "SYSTEMROOT",
                    "WINDIR",
                    "TEMP",
                    "TMP",
                    "TMPDIR",
                    "VIRTUAL_ENV",
                    "CONDA_PREFIX",
                }
                or key.startswith("LC_")
            }
            # Execution
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=self.generated_files_dir,  # Ensures files save to the right place
                env=child_env,
            )

            self.active_processes[execution_id] = proc
            exit_code = await self._stream_process_output(proc, websocket, execution_id)
            if exit_code != 0:
                raise RuntimeError(f"Python execution exited with status {exit_code}.")

            # Upload files
            uploaded_files, failed_files = await self._upload_generated_files(
                user_id=user_id
            )
            if failed_files:
                await websocket.send_json(
                    {"error": "Artifact upload failed: " + ", ".join(failed_files)}
                )

            await websocket.send_json(
                {
                    "status": "complete",
                    "execution_id": execution_id,
                    "uploaded_files": uploaded_files,
                }
            )
        except Exception as e:
            self.logging_utility.error("Execution failed: %s", e, exc_info=True)
            try:
                await websocket.send_json(
                    {"error": "System Error: the execution failed unexpectedly."}
                )
            except Exception:
                pass
        finally:
            # Reap the process before unlocking or disposing its workspace.
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.communicate()
            # Cleanup
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            self.last_executed_script_path = None
            if self.run_id is None:
                try:
                    shutil.rmtree(self.generated_files_dir)
                except OSError:
                    pass
            else:
                os.utime(
                    os.path.dirname(self.generated_files_dir),
                    None,
                    follow_symlinks=False,
                )
            try:
                await websocket.close()
            except Exception:
                pass

    async def _stream_process_output(
        self, proc, websocket: WebSocket, execution_id: str
    ) -> int:
        try:
            while True:
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=30)
                if not line:
                    break
                # Stream logs back to client
                content = line.decode(errors="replace")
                if self.framed_stdout:
                    await websocket.send_json({"type": "stdout", "content": content})
                else:
                    await websocket.send_text(content)

            exit_code = await proc.wait()
            await websocket.send_json(
                {
                    "status": "process_complete",
                    "exit_code": exit_code,
                    "execution_id": execution_id,
                }
            )
            return exit_code
        except asyncio.TimeoutError as exc:
            raise RuntimeError("Execution output timed out (30s idle limit).") from exc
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

    async def _upload_generated_files(self, user_id: str) -> tuple[list, list]:
        uploaded_files = []
        failed_files = []
        persistent = self.run_id is not None
        previous = load_uploads(self.generated_files_dir) if persistent else {}
        current = {}

        for filename in sorted(os.listdir(self.generated_files_dir)):
            path = os.path.join(self.generated_files_dir, filename)
            if path == self.last_executed_script_path:
                continue
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            try:
                digest = fingerprint(path) if persistent else None
                if persistent and previous.get(filename) == digest:
                    current[filename] = digest
                    continue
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

        return uploaded_files, failed_files
