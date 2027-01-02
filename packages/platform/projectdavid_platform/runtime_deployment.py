"""What a deployment takes from this release for a runtime that its operator keeps by hand.

``pdavid`` brings every definition of a release to a runtime. A deployment that exchanges images
takes those of the services that the operator named, and writes down what it leaves:

    python -m projectdavid_platform.runtime_deployment RUNTIME --services nginx,otel-collector

RUNTIME holds copies of the runtime's compose file and of the files that these services mount. The
overlay, and the files that it mounts in the place of shipped ones, are written beside them. The
answer is one line of JSON that holds names alone, no value of a setting.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from . import __version__
from .runtime_exposure import COLLECTOR, PROXY
from .runtime_reconcile import (
    RuntimeReconciliationError,
    load_compose,
    overlay_text,
    runtime_additions,
)

COMPOSE = "docker-compose.yml"
OVERLAY = ".projectdavid-reconciled.yml"
#: A setting without which Compose reads no file that names it.
_ASKED = re.compile(r"\$\{(\w+):?\?")


def _names(value: Any) -> Iterator[str]:
    """The names in one of Compose's lists or mappings of networks, volumes or services."""
    if isinstance(value, Mapping):
        yield from value
    for entry in value if isinstance(value, list) else ():
        if isinstance(entry, Mapping):
            yield str(entry.get("source", ""))
        else:
            yield str(entry).split(":", 1)[0]


def _part(additions: Mapping, services: Sequence[str]) -> dict:
    """What ``additions`` says of ``services``, with the networks and volumes that they name."""
    chosen = {
        name: additions["services"][name]
        for name in services
        if name in (additions.get("services") or {})
    }
    part: dict = {"services": chosen} if chosen else {}
    for kind in ("networks", "volumes"):
        used = {
            name for service in chosen.values() for name in _names(service.get(kind))
        }
        brought = {k: v for k, v in (additions.get(kind) or {}).items() if k in used}
        if brought:
            part[kind] = brought
    return part


def _settings(service: Mapping) -> list[str]:
    """The names of what an overlay says of a service."""
    found = [key for key in service if key != "environment"]
    environment = service.get("environment") or ()
    return sorted(found) + sorted(
        "environment " + str(entry).split("=", 1)[0] for entry in environment
    )


def take(runtime: Path, services: Sequence[str]) -> dict[str, Any]:
    """Write the overlay of ``runtime`` for ``services``, and say by name what it holds."""
    bundled = Path(__file__).parent
    local = runtime / COMPOSE
    known = load_compose(local.read_text(encoding="utf-8")).get("services") or {}
    for name in services:
        if name not in known:
            raise RuntimeReconciliationError(f"{name} is no service of this runtime")
    additions, warnings = runtime_additions(
        packaged_compose=(bundled / COMPOSE).read_text(encoding="utf-8"),
        local_compose=local,
        packaged_nginx=(bundled / "docker/nginx/nginx.conf").read_text("utf-8"),
        packaged_collector=(bundled / "docker/otel/otel-config.yaml").read_text(
            "utf-8"
        ),
    )
    for file in (PROXY, COLLECTOR):
        if file.service not in services:
            (runtime / file.copy).unlink(missing_ok=True)
    part = _part(additions, services)
    for name, service in (part.get("services") or {}).items():
        for other in _names(service.get("depends_on")):
            if other not in known:
                raise RuntimeReconciliationError(
                    f"{name} needs {other}, which this runtime does not have"
                )
    text = overlay_text(part)
    if text is not None:
        (runtime / OVERLAY).write_text(text, encoding="utf-8")
    return {
        "release": __version__,
        "taken": {
            name: _settings(service)
            for name, service in (part.get("services") or {}).items()
        },
        "left": {
            name: _settings(service) if name in known else ["a new service"]
            for name, service in (additions.get("services") or {}).items()
            if name not in services
        },
        "asks": sorted(set(_ASKED.findall(text or ""))),
        "warnings": warnings,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("--services", required=True)
    args = parser.parse_args(argv)
    try:
        said = take(args.runtime, [s for s in args.services.split(",") if s])
    except (OSError, RuntimeReconciliationError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    print(json.dumps(said))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
