import asyncio
import logging
import os
import sys
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.training.db.database import SessionLocal, wait_for_db
from src.api.training.routers import training_router
from src.api.training.services.lease_service import (
    acquire_api_lease,
    release_api_lease,
    renew_api_lease,
)
from src.api.training.services.liveness import SWEEP_SECONDS, sweep
from src.api.training.services.training_service import get_redis_client

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger(__name__)

# Generated once per process — identity of THIS instance
INSTANCE_ID = str(uuid.uuid4())

# Block until MySQL is ready
wait_for_db()

# ──────────────────────────────────────────────────────────────────────────────
# CLUSTER MANAGEMENT DAEMON
# ──────────────────────────────────────────────────────────────────────────────


async def cluster_maintenance_loop(r):
    """
    Renews the singleton API lease every 20 seconds.

    Hard exits if the lease is lost — prevents split-brain metadata writes
    when two training-api instances start simultaneously.

    Node reaping and GPU allocation tracking are no longer performed here.
    GPU resource management is handled by Ray (inference-worker) and the
    InferenceReconciler. ComputeNode / GPUAllocation tables are legacy and
    will be dropped in a future migration.
    """
    logger.info("🔄 Cluster maintenance loop started.")
    while True:
        await asyncio.sleep(20)

        if not renew_api_lease(r, INSTANCE_ID):
            logger.critical(
                "🛑 API LEASE LOST. Shutting down to prevent metadata corruption."
            )
            os._exit(1)


def _sweep_once(r):
    with SessionLocal() as db:
        sweep(db, r)


async def sweeper_loop(r):
    """End the jobs and preparations whose process stopped, and queue lost jobs again
    (INV-TRN-06). It runs off the event loop."""
    while True:
        try:
            await asyncio.to_thread(_sweep_once, r)
        except Exception as exc:
            logger.error("Training sweeper failed: %s", exc)
        await asyncio.sleep(SWEEP_SECONDS)


# ──────────────────────────────────────────────────────────────────────────────
# LIFESPAN
# ──────────────────────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ──
    r = get_redis_client()

    # Attempt to claim the singleton lease — blocks startup if another master exists
    if not acquire_api_lease(r, INSTANCE_ID):
        logger.error(
            "❌ STARTUP BLOCKED: Another Training API instance is already Master. "
            "Ensure no other instance is running before starting."
        )
        sys.exit(1)

    logger.info(f"👑 Instance [{INSTANCE_ID}] claimed Master lease.")

    # Note: training-api does NOT connect to Ray directly.
    # Resource availability is queried via the Ray dashboard HTTP API
    # (http://inference_worker:8265/api/v0/nodes) in deployment_service.py.
    # This avoids GCC port conflicts and requires no Ray init here.

    maintenance_task = asyncio.create_task(cluster_maintenance_loop(r))
    sweeper_task = asyncio.create_task(sweeper_loop(r))

    yield

    # ── Shutdown ──
    maintenance_task.cancel()
    sweeper_task.cancel()
    # Explicitly release the lease so a new instance can start immediately
    # without waiting for the 30s TTL to expire
    if release_api_lease(r, INSTANCE_ID):
        logger.info(
            f"🔓 Instance [{INSTANCE_ID}] released Master lease. Cluster is free."
        )


# ──────────────────────────────────────────────────────────────────────────────
# APP FACTORY
# ──────────────────────────────────────────────────────────────────────────────


def create_app(init_db: bool = True) -> FastAPI:
    logger.info("Creating Training API app")

    app = FastAPI(
        title="ProjectDavid — Training Service",
        description="Private OpenAI-in-a-box Fine-Tuning Pipeline & GPU Mesh",
        version="2.0.0",
        docs_url="/docs",
        openapi_url="/openapi.json",
        lifespan=lifespan,
        # As the API: a JSON body sent without a Content-Type is read.
        strict_content_type=False,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # All routers are registered via the training_router aggregator.
    # See src/api/training/routers/__init__.py for the full routing table.
    app.include_router(training_router, prefix="/v1")

    @app.get("/")
    def read_root():
        return {
            "service": "training",
            "status": "online",
            "instance_id": INSTANCE_ID,
            "cluster_management": "active",
        }

    @app.get("/health")
    def health_check():
        return {"status": "ok", "instance_id": INSTANCE_ID}

    return app


app = create_app()
