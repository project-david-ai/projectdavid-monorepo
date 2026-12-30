import asyncio
import logging
import os

from fastapi import FastAPI
from sandbox.routers import coding as coding_routes
from sandbox.routers.v1 import v1_router
from sandbox.services.coding import installed as coding_installed
from sandbox.services.coding.billing import SessionTime
from sandbox.services.coding.service import CodingService
from sandbox.services.core_artifacts import (
    hold_session_time,
    report_coding_event,
    report_session_time,
)
from sandbox.services.isolation import create_runtime, startup_check
from sandbox.services.run_workspaces import (
    SWEEP_SECONDS,
    sweep_beside_coding_sessions,
    sweep_shell_workspaces,
)
from sandbox.services.shell_session import SESSIONS_BASE_DIR

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)


def create_app():
    # As the API: a JSON body sent without a Content-Type is read.
    app = FastAPI(strict_content_type=False)
    app.include_router(v1_router, prefix="/ws")
    app.include_router(coding_routes.coding_router, prefix="/ws")

    @app.get("/")
    def read_root():
        logger.info("Root endpoint accessed")
        return {"message": "Welcome to the API!"}

    return app


app = create_app()


async def _workspace_sweeper():
    while True:
        coding = coding_installed.service()
        try:
            base = os.path.join(os.getcwd(), "account_executions")
            # Live coding sessions mount only coding workspaces: the sweeps run beside them.
            sweep_beside_coding_sessions(base, coding)
        except OSError:
            logger.warning("Run workspace sweep failed.")
        try:
            removed, failed = sweep_shell_workspaces(SESSIONS_BASE_DIR, coding)
            if failed:
                logger.warning(
                    "Residual shell workspace sweep: removed=%d failed=%d",
                    removed,
                    failed,
                )
            elif removed:
                logger.info(
                    "Residual shell workspace sweep: removed=%d failed=%d",
                    removed,
                    failed,
                )
        except OSError:
            logger.warning("Residual shell workspace sweep failed.")
        await asyncio.sleep(SWEEP_SECONDS)


#: How often idle and over-age coding sessions and expired workspaces are swept.
CODING_SWEEP_SECONDS = 30


async def _record_coding_event(kind, session, details):
    await report_coding_event(session.run_id, session.attempt_id, kind, details)


def _coding_service(isolation):
    """Coding sessions run only in the runtime that the start-up check found ready."""
    runtime = None
    if isolation.get("state") == "ready":
        try:
            runtime = create_runtime()
        except Exception:
            runtime = None
    return CodingService.from_env(
        os.environ,
        runtime,
        events=_record_coding_event,
        billing=SessionTime(hold_session_time, report_session_time),
    )


async def _coding_sweeper():
    while True:
        await asyncio.sleep(CODING_SWEEP_SECONDS)
        coding = coding_installed.service()
        if coding is None:
            continue
        try:
            await coding.sweep()
        except Exception:
            logger.warning("Coding session sweep failed.")


@app.on_event("startup")
async def startup_event():
    logger.info("Starting FastAPI App")
    loop = asyncio.get_running_loop()
    # Select and verify the isolation runtime once. A runtime that is
    # configured but cannot start code makes every execution fail closed.
    app.state.isolation = await loop.run_in_executor(None, startup_check)
    # Coding sessions (spec 016) need that runtime to be gVisor and a usable environment;
    # otherwise every coding call is refused in fixed words and the rest carries on.
    coding = await loop.run_in_executor(None, _coding_service, app.state.isolation)
    coding_installed.state["service"] = coding
    logger.info("Coding sessions: %s", coding.status())
    app.state.workspace_sweeper = asyncio.create_task(_workspace_sweeper())
    app.state.coding_sweeper = asyncio.create_task(_coding_sweeper())


@app.on_event("shutdown")
async def shutdown_event():
    logger.info("Shutting down FastAPI App")
    for name in ("workspace_sweeper", "coding_sweeper"):
        task = getattr(app.state, name, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    coding = coding_installed.service()
    if coding is not None:
        await coding.close_all()
