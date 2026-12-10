import asyncio
import os

from fastapi import FastAPI
from sandbox.routers.v1 import v1_router
from sandbox.services.logging_service import LoggingUtility
from sandbox.services.run_workspaces import SWEEP_SECONDS, sweep_idle_workspaces

logging_utility = LoggingUtility()


def create_app():
    app = FastAPI()
    app.include_router(v1_router, prefix="/ws")

    @app.get("/")
    def read_root():
        logging_utility.info("Root endpoint accessed")
        return {"message": "Welcome to the API!"}

    return app


app = create_app()


async def _workspace_sweeper():
    while True:
        try:
            sweep_idle_workspaces(os.path.join(os.getcwd(), "account_executions"))
        except OSError:
            logging_utility.warning("Run workspace sweep failed.")
        await asyncio.sleep(SWEEP_SECONDS)


@app.on_event("startup")
async def startup_event():
    logging_utility.info("Starting FastAPI App")
    app.state.workspace_sweeper = asyncio.create_task(_workspace_sweeper())


@app.on_event("shutdown")
async def shutdown_event():
    logging_utility.info("Shutting down FastAPI App")
    task = getattr(app.state, "workspace_sweeper", None)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
