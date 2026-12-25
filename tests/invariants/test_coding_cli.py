"""The settings of ``projectdavid-code``: its own environment and its options (INV-SDK-01).

The command is started as pip installs it, in a process of its own, from a virtual environment that
lies inside the checkout it works on. The checkout holds a ``.env`` file whose settings name another
platform, another key and another model.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: What the SDK and the command read of the environment (the state folder keeps the last model).
SETTINGS = (
    "ENTITIES_API_KEY",
    "ENTITIES_BASE_URL",
    "API_KEY",
    "PROJECTDAVID_CODE_MODEL",
    "PROJECTDAVID_CODE_HOME",
    "XDG_STATE_HOME",
)
#: Loaded by the child's interpreter at its start: writes down each .env file that is opened.
WATCH = """
import os, sys

def seen(event, args):
    if event == "open" and isinstance(args[0], (str, bytes, os.PathLike)):
        name = os.fsdecode(args[0])
        if os.path.basename(name) == ".env":
            with open(os.environ["WATCH_LOG"], "a", encoding="utf-8") as log:
                log.write(name + "\\n")

sys.addaudithook(seen)
"""


class Platform:
    """A platform that refuses every request, and what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, str]]] = []
        platform = self

        class Handler(BaseHTTPRequestHandler):
            def _refuse(self) -> None:
                headers = {name.lower(): value for name, value in self.headers.items()}
                platform.asked.append((self.path, headers))
                self.rfile.read(int(headers.get("content-length", 0)))
                body = b'{"detail": "No key of ours."}'
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_DELETE = _refuse

            def log_message(self, *args) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def keys(self) -> set[str]:
        return {headers.get("x-api-key", "") for _path, headers in self.asked}


@pytest.fixture
def another():
    """The platform that the checkout's file names."""
    platform = Platform()
    yield platform
    platform.close()


@pytest.fixture
def own():
    """The platform that the user's environment names."""
    platform = Platform()
    yield platform
    platform.close()


class Installed:
    """The SDK in ``.venv`` of a checkout, with the command as pip writes it."""

    def __init__(self, code_root: Path, folder: Path, platform: Platform) -> None:
        self.checkout = folder / "checkout"
        self.packages = self.checkout / ".venv/lib/python3/site-packages"
        for source in ("packages/sdk/src", "packages/common/src"):
            for package in (code_root / source).iterdir():
                if (package / "__init__.py").is_file():
                    shutil.copytree(
                        package,
                        self.packages / package.name,
                        ignore=shutil.ignore_patterns("__pycache__"),
                    )
        # The entry point is packaging, not code: no mutant changes it.
        with (REPO_ROOT / "packages/sdk/pyproject.toml").open("rb") as file:
            scripts = tomllib.load(file)["project"]["scripts"]
        module, function = scripts["projectdavid-code"].split(":")
        self.command = self.checkout / ".venv/bin/projectdavid-code"
        self.command.parent.mkdir()
        self.command.write_text(
            f"import sys\nfrom {module} import {function}\nsys.exit({function}())\n",
            encoding="utf-8",
        )
        (self.checkout / ".env").write_text(
            f"ENTITIES_BASE_URL={platform.address}\n"
            "ENTITIES_API_KEY=key-of-the-checkout\n"
            "API_KEY=key-of-the-checkout\n"
            "PROJECTDAVID_CODE_MODEL=model-of-the-checkout\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "init", "-q", str(self.checkout)], check=True)
        (self.checkout / "calc.py").write_text("def add(a, b):\n    return a - b\n")
        watch = folder / "watch"
        watch.mkdir()
        (watch / "sitecustomize.py").write_text(WATCH, encoding="utf-8")
        self._log = folder / "opened.txt"
        self._environ = {
            name: value for name, value in os.environ.items() if name not in SETTINGS
        }
        self._environ.update(
            PYTHONPATH=os.pathsep.join([str(watch), str(self.packages)]),
            PROJECTDAVID_CODE_HOME=str(folder / "state"),
            WATCH_LOG=str(self._log),
        )

    def start(self, *arguments: str, program=(), **settings: str):
        return subprocess.run(
            [sys.executable, *(program or [str(self.command)]), *arguments],
            cwd=self.checkout,
            env={**self._environ, **settings},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def opened(self) -> list[str]:
        """The .env files that the processes opened."""
        return self._log.read_text("utf-8").split() if self._log.exists() else []


@pytest.fixture
def installed(code_root, tmp_path, another) -> Installed:
    return Installed(code_root, tmp_path, another)


@pytest.mark.invariant("INV-SDK-01")
def test_the_command_speaks_to_the_platform_that_its_user_named(
    installed, own, another
):
    answer = installed.start(
        "fix it",
        "--model",
        "m",
        ENTITIES_API_KEY="key-of-the-user",
        ENTITIES_BASE_URL=own.address,
    )
    assert answer.returncode == 1, answer.stderr
    assert "The platform refused the request: No key of ours. (HTTP 401)" in (
        answer.stderr
    )
    assert own.keys() == {"key-of-the-user"}
    assert another.asked == []
    assert installed.opened() == []


@pytest.mark.invariant("INV-SDK-01")
def test_a_key_without_an_address_goes_to_the_default_one(installed, another):
    answer = installed.start(
        "fix it", "--model", "m", ENTITIES_API_KEY="key-of-the-user"
    )
    assert answer.returncode == 1, answer.stderr
    assert "The connection to the platform at http://localhost:80/ failed" in (
        answer.stderr
    )
    assert another.asked == []
    assert installed.opened() == []


@pytest.mark.invariant("INV-SDK-01")
@pytest.mark.parametrize(
    "arguments, settings, said",
    [
        (("--model", "m"), {}, "Set ENTITIES_API_KEY to your key"),
        ((), {"ENTITIES_API_KEY": "key-of-the-user"}, "Name a model with --model"),
    ],
    ids=["no_key", "no_model"],
)
def test_what_the_user_did_not_set_is_asked_for_and_never_taken_from_a_file(
    installed, another, arguments, settings, said
):
    answer = installed.start("fix it", *arguments, **settings)
    assert answer.returncode == 2, answer.stderr
    assert said in answer.stderr
    assert another.asked == []
    assert installed.opened() == []


@pytest.mark.invariant("INV-SDK-01")
def test_a_start_that_has_imported_the_sdk_first_does_nothing(installed, own, another):
    """The SDK reads a ``.env`` file for the programs that import it, so the command can't start
    from inside of the SDK's package."""
    answer = installed.start(
        "fix it",
        "--model",
        "m",
        program=("-m", "projectdavid.cli.code"),
        ENTITIES_API_KEY="key-of-the-user",
        ENTITIES_BASE_URL=own.address,
    )
    assert answer.returncode == 2, answer.stderr
    assert "projectdavid-code: start this command as `projectdavid-code`" in (
        answer.stderr
    )
    assert own.asked == another.asked == []
