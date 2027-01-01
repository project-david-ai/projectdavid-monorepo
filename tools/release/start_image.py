#!/usr/bin/env python3
"""Start an image of Core as its users will, and ask it what it contains.

  start_image.py COMPONENT IMAGE [--list FILE]

A build proves that an image could be made, not that its service starts. CI asks this of the image
of a change, and a release asks it of the published image before that gets its version.

1. The packages. An image keeps the check that ran while it was built
   (apps/core/docker/siblings/image_packages.py), which finds each of this repository's packages
   once, at its listed version. FILE is the list that this release wrote: an image that was made
   from another one, out of a build cache for instance, is refused.
2. The service. The image's own command starts it, with an empty database and a Redis of its own
   where it needs them, and it has to answer. The API migrates that database; afterwards every
   table and column that the ORM in the image names has to be there, and a request that reads it
   has to work.

Two images are not started: vLLM needs a GPU, and the ingestion workers need the vector database
and the file storage. The modules of their services are imported instead.

Needs Docker and the standard library. The containers and their network are gone afterwards.
"""
from __future__ import annotations

import argparse
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "packages/platform/projectdavid_platform/docker-compose.yml"
RULES = ROOT / "tools/ci/core_components.json"
PACKAGES = "/opt/projectdavid/siblings"
DATABASE_URL = "mysql+pymysql://start:start@db:3306/start"
#: Longest time that a database, and that a service with its migrations, may take to answer.
DATABASE_SECONDS, SERVICE_SECONDS = 120, 300


class StartError(RuntimeError):
    """The image is not fit to be published."""


@dataclass(frozen=True)
class Service:
    """How one image is asked. ``answers`` are (path, headers, expected status)."""

    port: int = 0
    answers: tuple = ()
    needs_stores: bool = False
    environment: dict = field(default_factory=dict)
    imports: str = ""
    base: bool = False


STORES = {"DATABASE_URL": DATABASE_URL, "REDIS_URL": "redis://redis:6379/0"}
SERVICES = {
    "api": Service(
        port=9000,
        # A key that nobody has: to refuse it, the API reads its table of keys.
        answers=(("/openapi.json", {}, 200), ("/v1/assistants", {"X-API-Key": "ad_nobody"}, 401)),
        needs_stores=True,
        environment={**STORES, "STORAGE_BACKEND": "local", "STORAGE_LOCAL_ROOT": "/app/shared_data"},
    ),
    # Without the kernel features of a sandbox host it answers and refuses to run anybody's code.
    "sandbox": Service(port=8000, answers=(("/", {}, 200),)),
    "training": Service(port=9001, answers=(("/health", {}, 200),), needs_stores=True, environment=STORES),
    "router": Service(port=9100, answers=(("/_router/health", {}, 200),)),
    "ingestion": Service(
        environment={"DATABASE_URL": DATABASE_URL},
        imports="from src.api.entities_api.services.ingestion import worker, query_runtime",
    ),
    "inference": Service(
        environment={"DATABASE_URL": DATABASE_URL},
        imports="import huggingface_hub, inference_worker",
        base=True,
    ),
}


def docker(*args: str, check: bool = True) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and done.returncode:
        raise StartError(f"docker {' '.join(args[:2])} failed: {(done.stderr or done.stdout).strip()[-3000:]}")
    return done.stdout


def store_images() -> tuple[str, str]:
    """MySQL and Redis as the platform runs them, by their digests."""
    text = COMPOSE.read_text(encoding="utf-8")
    return tuple(re.search(rf"image: ({name}:\S+)", text)[1] for name in ("mysql", "redis"))


def status(url: str, headers: dict) -> int:
    """The status of an answer, 0 when nobody answers. Never through a proxy: it is this machine."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:
        return 0


def until(what: str, look, seconds: float, sleep=time.sleep, clock=time.monotonic) -> None:
    end = clock() + seconds
    while not look():
        if clock() > end:
            raise StartError(f"{what} did not answer within {seconds:.0f} seconds")
        sleep(1)


def check_packages(component: str, image: str, wanted: Path | None) -> None:
    """The image's own check, and its list against the one that this release wrote."""
    service, python = SERVICES[component], "python3"
    run = ("run", "--rm", "--network", "none", "--entrypoint", python, image)
    base = ["--base"] if service.base else []
    print(docker(*run, f"{PACKAGES}/image_packages.py", "check", component, *base).strip())
    if wanted is not None:
        read = f"import pathlib; print(pathlib.Path('{PACKAGES}/locked/{component}.txt').read_text())"
        there = docker(*run, "-c", read).strip()
        if there != wanted.read_text(encoding="utf-8").strip():
            raise StartError(f"{image} was built from another list than this release's:\n{there}")


def start(component: str, image: str, name: str) -> None:
    """Start the service, ask it, and take its log when it does not answer."""
    service = SERVICES[component]
    environment = [f"--env={key}={value}" for key, value in service.environment.items()]
    if service.imports:
        docker("run", "--rm", "--network", "none", *environment, "--entrypoint", "python3", image, "-c", service.imports)
        print(f"{component}: its modules can be imported")
        return
    docker("network", "create", name)
    if service.needs_stores:
        mysql, redis = store_images()
        values = {"MYSQL_ROOT_PASSWORD": "start", "MYSQL_DATABASE": "start", "MYSQL_USER": "start", "MYSQL_PASSWORD": "start"}
        docker(
            "run", "--detach", "--name", f"{name}-db", "--network", name, "--network-alias", "db",
            *(f"--env={key}={value}" for key, value in values.items()), mysql,
        )
        docker("run", "--detach", "--name", f"{name}-redis", "--network", name, "--network-alias", "redis", redis)
        # Over TCP: while MySQL prepares its data, a server without a network answers on the socket.
        ping = ("exec", f"{name}-db", "mysql", "-h127.0.0.1", "-ustart", "-pstart", "-e", "SELECT 'here'", "start")
        until("the database", lambda: "here" in docker(*ping, check=False), DATABASE_SECONDS)
    docker(
        "run", "--detach", "--name", name, "--network", name, *environment,
        "--publish", f"127.0.0.1::{service.port}", image,
    )  # fmt: skip

    def lives() -> bool:
        state = json.loads(docker("inspect", name))[0]["State"]
        if not state["Running"]:
            raise StartError(f"the service stopped with {state['ExitCode']}")
        return True

    try:
        lives()
        address = "http://" + docker("port", name, f"{service.port}/tcp").split()[0]
        path, headers, expected = service.answers[0]
        until(component, lambda: lives() and status(address + path, headers) == expected, SERVICE_SECONDS)
        for path, headers, expected in service.answers:
            if (got := status(address + path, headers)) != expected:
                raise StartError(f"{path} answered {got or 'nothing'}, not {expected}")
            print(f"{component}: {path} answers {expected}")
        if component == "api":
            check = (f"{PACKAGES}/image_packages.py", "check", component, "--database")
            print(docker("exec", name, "python3", *check).strip())
        lives()
    except StartError:
        done = subprocess.run(["docker", "logs", "--tail", "150", name], capture_output=True, text=True, errors="replace")
        print((done.stdout + done.stderr)[-12000:], file=sys.stderr)
        raise


def clean(name: str) -> None:
    for container in (name, f"{name}-db", f"{name}-redis"):
        docker("rm", "--force", "--volumes", container, check=False)
    docker("network", "rm", name, check=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("component", choices=sorted(SERVICES))
    parser.add_argument("image")
    parser.add_argument("--list", type=Path, help="the image's list as this release wrote it")
    args = parser.parse_args()
    name = f"start-{args.component}-{secrets.token_hex(4)}"
    try:
        if json.loads(RULES.read_text(encoding="utf-8"))["components"][args.component].get("siblings"):
            check_packages(args.component, args.image, args.list)
        start(args.component, args.image, name)
    except StartError as error:
        sys.exit(f"{args.image}: {error}")
    finally:
        clean(name)
    print(f"{args.image} starts")


if __name__ == "__main__":
    main()
