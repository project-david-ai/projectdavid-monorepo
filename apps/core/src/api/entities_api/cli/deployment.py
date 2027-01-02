"""What a deployment asks of the release that it puts in place.

    python -m src.api.entities_api.cli.deployment in-flight
    python -m src.api.entities_api.cli.deployment connections
    python -m src.api.entities_api.cli.deployment acceptance --address URL --model MODEL < key

``tools/deploy/core-production.py`` runs the first before it stops a service, the second in the
container of the new API, and the third from outside, as the program of a customer would. Each
answers with one line of JSON: names, numbers and times, never a key, an id or a word that a model or
a customer wrote.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import logging
import os
import secrets
import signal
import sys
import time
from typing import Any, Callable, Sequence

#: A request without a Run that began longer ago than this was cut off: nobody waits for it.
REQUEST_SECONDS = 900
#: How long a connection may take.
CONNECTION_SECONDS = 5
#: How long the whole acceptance may take, all its tries together.
ACCEPTANCE_SECONDS = 420
#: Between two tries, for a model that was asked too much at that moment.
PAUSE_SECONDS = 10
NOTE = "deployment-check.txt"


class NotAccepted(Exception):
    """What the release did not do, in words of this file alone."""


class TookTooLong(BaseException):
    """The end of the time for the whole acceptance, which no ``except Exception`` takes."""


def in_flight(now: float) -> dict[str, int]:
    """What a restart would cut off now: Runs, requests without one, and documents."""
    from projectdavid_orm import InferenceUsageAttempt
    from sqlalchemy import func, select

    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.harness import lease
    from src.api.entities_api.models.models import Run, VectorStoreFile
    from src.api.entities_api.services.inference_usage_service import _TERMINAL
    from src.api.entities_api.services.run_claim import ENDED_STATUSES
    from src.api.entities_api.services.run_metadata_policy import EXECUTION_CLAIM_KEY

    seen = Run.meta_data[(EXECUTION_CLAIM_KEY, "seen_at")].as_integer()
    counted = {
        "runs": select(func.count(Run.id)).where(
            Run.status.not_in(sorted(ENDED_STATUSES)),
            seen >= int(now) - lease.stall_seconds(),
        ),
        "requests": select(func.count(InferenceUsageAttempt.attempt_id)).where(
            InferenceUsageAttempt.run_id.is_(None),
            InferenceUsageAttempt.transport_status.not_in(sorted(_TERMINAL)),
            InferenceUsageAttempt.created_at_us
            >= int((now - REQUEST_SECONDS) * 1_000_000),
        ),
        "documents": select(func.count(VectorStoreFile.id)).where(
            VectorStoreFile.lease_expires_at > int(now)
        ),
    }
    with SessionLocal() as db:
        return {name: int(db.scalar(query) or 0) for name, query in counted.items()}


def connections() -> dict[str, bool]:
    """Whether the API's container reaches its stores with the credentials that it has."""

    def database() -> None:
        from sqlalchemy import text

        from src.api.entities_api.db.database import engine

        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    def redis() -> None:
        from redis import Redis

        address = os.environ["REDIS_URL"]
        limits = {"socket_timeout": CONNECTION_SECONDS}
        with Redis.from_url(
            address, socket_connect_timeout=CONNECTION_SECONDS, **limits
        ) as client:
            client.ping()

    def qdrant() -> None:
        from qdrant_client import QdrantClient

        client = QdrantClient(
            url=os.environ["QDRANT_URL"],
            api_key=os.getenv("QDRANT_API_KEY") or None,
            timeout=CONNECTION_SECONDS,
        )
        client.get_collections()

    def answers(ask: Callable[[], None]) -> bool:
        try:
            ask()
            return True
        except Exception:
            return False

    return {ask.__name__: answers(ask) for ask in (database, redis, qdrant)}


def _instructions(nonce: str) -> str:
    return f"""Call the code interpreter twice, one call after the other, each time with exactly the code below.

First call:
from pathlib import Path
Path("{NOTE}").write_text("{nonce}")
print("written")

Second call, after the first one has answered:
import hashlib
from pathlib import Path
print(hashlib.sha256(Path("{NOTE}").read_bytes()).hexdigest())

Then answer with the one word: done"""


def _run(address: str, key: str, model: str, clean: list[Callable[[], Any]]) -> None:
    """One Run whose model writes a file in the sandbox, reads it in a second call, and leaves it
    to be downloaded. ``clean`` gets what takes its records away."""
    import httpx
    from projectdavid import Entity
    from projectdavid.events import (
        CodeExecutionGeneratedFileEvent,
        CodeExecutionOutputEvent,
    )

    client, nonce = Entity(base_url=address, api_key=key), secrets.token_hex(16)
    assistant = client.assistants.create_assistant(
        name="Deployment check",
        model=model,
        tools=[{"type": "code_interpreter"}],
        max_turns=6,
    )
    clean.append(
        lambda: client.assistants.delete_assistant(assistant.id, permanent=True)
    )
    thread = client.threads.create_thread()
    clean.append(lambda: client.threads.delete_thread(thread.id))
    message = client.messages.create_message(
        thread_id=thread.id, content=_instructions(nonce), assistant_id=assistant.id
    )
    run = client.runs.create_run(assistant_id=assistant.id, thread_id=thread.id)
    stream = client.synchronous_inference_stream
    stream.setup(
        thread_id=thread.id,
        assistant_id=assistant.id,
        message_id=message.id,
        run_id=run.id,
    )
    printed, files = "", []
    for event in stream.stream_events(model=model):
        if isinstance(event, CodeExecutionOutputEvent):
            printed += event.content
        elif isinstance(event, CodeExecutionGeneratedFileEvent):
            files.append(event)
            clean.append(
                lambda file_id=event.file_id: client.files.delete_file(file_id)
            )
    if client.runs.retrieve_run(run.id).status != "completed":
        raise NotAccepted("the Run did not complete")
    if hashlib.sha256(nonce.encode()).hexdigest() not in printed:
        raise NotAccepted("the second call did not read the file of the first")
    found = [file.url for file in files if file.filename == NOTE and file.url]
    if not found:
        raise NotAccepted("the file of the code interpreter did not come back")
    if httpx.get(found[-1], timeout=30, follow_redirects=True).text != nonce:
        raise NotAccepted("the download of the file is not what was written")


def acceptance(address: str, key: str, model: str, attempts: int) -> dict[str, Any]:
    """What a customer does, through the public address: a request that is refused, and a Run
    with the code interpreter, which a model may need more than one try for."""
    import httpx

    address = address.rstrip("/")
    health = httpx.get(f"{address}/v1/health", timeout=15)
    if health.status_code != 200 or health.json().get("database") is not True:
        raise NotAccepted("the public address is not healthy")
    if httpx.get(f"{address}/v1/assistants", timeout=15).status_code != 401:
        raise NotAccepted("a request without a key was not refused")
    attempt = 0
    while True:
        attempt += 1
        clean: list[Callable[[], Any]] = []
        began = time.monotonic()
        try:
            _run(address, key, model, clean)
            return {"attempts": attempt, "seconds": round(time.monotonic() - began, 1)}
        except Exception:
            if attempt >= attempts:
                raise
        finally:
            for step in reversed(clean):
                with contextlib.suppress(Exception):
                    step()
        time.sleep(PAUSE_SECONDS)


def _too_long(*_: Any) -> None:
    raise TookTooLong


def _reason(error: BaseException) -> str:
    """An error by its kind and its HTTP status: its text may hold what was asked or answered."""
    if isinstance(error, NotAccepted):
        return str(error)
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None) or getattr(
        error, "status_code", None
    )
    return type(error).__name__ + (f" {status}" if isinstance(status, int) else "")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("in-flight")
    commands.add_parser("connections")
    accept = commands.add_parser("acceptance")
    accept.add_argument("--address", required=True)
    accept.add_argument("--model", required=True)
    accept.add_argument("--attempts", type=int, default=3)
    args = parser.parse_args(argv)
    answer = sys.stdout
    logging.disable(logging.CRITICAL)
    said: dict[str, Any]
    with (
        contextlib.redirect_stdout(io.StringIO()),
        contextlib.redirect_stderr(io.StringIO()),
    ):
        try:
            if args.command == "in-flight":
                said = dict(in_flight(time.time()))
            elif args.command == "connections":
                said = dict(connections())
            else:
                signal.signal(signal.SIGALRM, _too_long)
                signal.alarm(ACCEPTANCE_SECONDS)
                key = sys.stdin.readline().strip()
                said = acceptance(args.address, key, args.model, args.attempts)
        except (Exception, TookTooLong) as error:
            said = {"failed": _reason(error)}
    print(json.dumps(said), file=answer)
    return int("failed" in said or any(value is False for value in said.values()))


if __name__ == "__main__":
    raise SystemExit(main())
