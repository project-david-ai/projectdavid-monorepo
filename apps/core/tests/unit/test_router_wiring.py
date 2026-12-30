"""The API serves every route once, and every router module of the package is mounted
(specs/001-platform-baseline T044)."""

from collections import Counter
from pathlib import Path

from fastapi.routing import iter_route_contexts

from src.api.entities_api.routers import api_router

ENTITIES = Path(__file__).resolve().parents[2] / "src" / "api" / "entities_api"


def test_no_route_is_mounted_twice():
    mounted = Counter(
        (method, route.path)
        for route in iter_route_contexts(api_router.routes)
        for method in route.methods or {"WEBSOCKET"}
    )
    assert mounted, "the router mounts nothing"
    assert not sorted(key for key, count in mounted.items() if count > 1)


def test_every_router_module_is_mounted():
    wiring = "".join(
        (ENTITIES / name).read_text(encoding="utf-8")
        for name in ("routers/__init__.py", "app.py")
    )
    unmounted = sorted(
        path.stem
        for path in (ENTITIES / "routers").glob("*.py")
        if path.stem != "__init__" and f"routers.{path.stem} import" not in wiring
    )
    assert not unmounted, unmounted
