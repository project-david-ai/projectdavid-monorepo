import logging
import os
import threading

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from src.api.entities_api.db.database import wait_for_databases
from src.api.entities_api.observability.tracing import setup_tracing
from src.api.entities_api.reference import describe, page
from src.api.entities_api.routers import api_router
from src.api.entities_api.routers.anthropic_compat_router import (
    router as anthropic_compat_router,
)
from src.api.entities_api.routers.computer_viewer_router import (
    router as computer_viewer_router,
)
from src.api.entities_api.routers.openai_compat_router import (
    router as openai_compat_router,
)
from src.api.entities_api.services import (
    agent_egress_client,
    coding_frames,
    coding_git,
    security_headers,
)
from src.api.entities_api.services.anthropic_messages_service import anthropic_enabled
from src.api.entities_api.services.aws_account_access import AwsAccessRefused
from src.api.entities_api.services.credential_service import CredentialService
from src.api.entities_api.services.deletion_journal import DeletionJournalMiddleware
from src.api.entities_api.services.mcp_sign_in import SignInRefused
from src.api.entities_api.services.openai_compat_service import compat_enabled
from src.api.entities_api.services.request_activity import RequestActivityMiddleware


def log_level() -> int:
    """The level of the API's log: the operator's ``LOG_LEVEL``, and INFO when it names no level.

    Never below INFO: a debug line, a library's or Core's own, holds requests and their answers,
    so what is said in a Run (INV-RUN-11).
    """
    asked = logging.getLevelName(os.getenv("LOG_LEVEL", "").strip().upper())
    return max(asked, logging.INFO) if isinstance(asked, int) else logging.INFO


# Only the program that starts configures the log. A module that did it at its import would come
# first, and this call would then change nothing (INV-ARC-12).
logging.basicConfig(
    level=log_level(), format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
logger = logging.getLogger(__name__)

wait_for_databases()


async def _invalid_request(
    request: Request, refused: RequestValidationError
) -> JSONResponse:
    """FastAPI's 422 without the values of the request, which may hold a secret (INV-INF-07).

    Each error names the place (``loc``), what was wrong (``msg``) and its ``type``.
    """
    named = ("type", "loc", "msg")
    errors = [{key: error[key] for key in named} for error in refused.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


async def _refused_sign_in(request: Request, refused: SignInRefused) -> JSONResponse:
    """Why an owner is not signed in to their MCP server: a fixed text, and its code."""
    return JSONResponse(
        status_code=refused.status,
        content={"detail": str(refused), "code": refused.code},
    )


async def _refused_aws_role(
    request: Request, refused: AwsAccessRefused
) -> JSONResponse:
    """Why an owner's AWS role is not kept: a fixed text, and a code that a client can act on."""
    status = {"off": 409, "not_aws": 409, "gone": 409, "unavailable": 503}
    return JSONResponse(
        status_code=status.get(refused.code, 422),
        content={"detail": str(refused), "code": refused.code},
    )


def create_app(init_db: bool = True) -> FastAPI:
    logger.info("Creating FastAPI app")

    app = FastAPI(
        title="Project David API",
        version="1.0.0",
        # The reference at describe.PAGE is Core's own; Swagger UI tries its calls.
        docs_url=f"{describe.PAGE}/try",
        swagger_ui_parameters={"showExtensions": False},
        redoc_url=None,
        openapi_url="/openapi.json",
        # A JSON body sent without a Content-Type is read, as it always was. Core takes its key
        # from a header, never from a cookie, so no other site can send a request as a user.
        strict_content_type=False,
        # Core traces with setup_tracing alone, which leaves out the signed download route
        # (INV-KNW-09); FastAPI's built-in telemetry would not, should it ever take over.
        telemetry={
            "tracing": False,
            "metrics": False,
            "logs": False,
            "auto_configure": False,
        },
    )

    # 🧠 OTel MUST be initialised before router binding
    setup_tracing(app)

    # CORS — allows ReDoc/Elements/Swagger to fetch openapi.json cross-origin
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # tighten to specific origins in production
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_middleware(DeletionJournalMiddleware)
    app.add_middleware(RequestActivityMiddleware)
    # After the other middlewares, so that their own answers carry the header too.
    security_headers.protect(app)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.add_exception_handler(AwsAccessRefused, _refused_aws_role)
    app.add_exception_handler(SignInRefused, _refused_sign_in)

    # Spec 017: with AGENT_EGRESS_UNSAFE_DIRECT, Core says at start that the connections that a
    # tenant or a model directs leave without the agent egress plane.
    app.router.add_event_handler("startup", agent_egress_client.announce_mode)
    # And whether its clients can be routed through the plane at all (httpx or httpcore may
    # have changed what the routing reads): it says so, rather than refuse every call unseen.
    app.router.add_event_handler("startup", agent_egress_client.check_routing)

    app.include_router(api_router, prefix="/v1")
    # A browser watches a computer shell here: the sandbox publishes no port (spec 013 T030).
    app.include_router(computer_viewer_router)

    # The OpenAI-compatible routes (spec 016) exist only when the operator turns them on; when
    # off they answer like any unknown path.
    if compat_enabled():
        app.include_router(
            openai_compat_router, prefix="/v1", tags=["OpenAI-compatible"]
        )
    # Anthropic's Messages API (spec 016, T076) under a prefix of its own: `POST /v1/messages`
    # is Core's own messages route.
    if anthropic_enabled():
        app.include_router(
            anthropic_compat_router,
            prefix="/anthropic/v1",
            tags=["Anthropic-compatible"],
        )

    if init_db:

        def validate_mcp_credential_configuration() -> None:
            CredentialService().validate_runtime_configuration()

        def validate_storage_runtime_configuration() -> None:
            from projectdavid_services.storage import validate_storage_configuration

            validate_storage_configuration()

        app.router.add_event_handler(
            "startup",
            validate_mcp_credential_configuration,
        )
        app.router.add_event_handler(
            "startup",
            validate_storage_runtime_configuration,
        )

        def close_git_sockets_when_off() -> None:
            # Spec 016 phase 2c: with the switch off, every git socket closes and every
            # token is revoked; nothing waits for it.
            threading.Thread(target=coding_git.close_all_when_off, daemon=True).start()

        app.router.add_event_handler("startup", close_git_sockets_when_off)

    # A stop of the process cancels the coding Runs that keep running in it, as it cancels a
    # Run whose stream is open, and ends their buffers (spec 016 T080).
    app.router.add_event_handler("shutdown", coding_frames.stop_all)

    @app.get("/")
    def read_root():
        logger.info("Root endpoint accessed")
        return {"message": "Welcome to the API!"}

    describe.install(app)
    page.install(app)
    return app


app = create_app()
