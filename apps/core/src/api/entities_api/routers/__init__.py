# src/api/entities_api/routers/__init__.py
from fastapi import APIRouter

from src.api.entities_api.routers.actions_router import router as actions_router
from src.api.entities_api.routers.admin_router import admin_router as admin_router
from src.api.entities_api.routers.api_key_router import auth_router
from src.api.entities_api.routers.api_key_router import router as api_key_router
from src.api.entities_api.routers.assistants_router import router as assistants_router
from src.api.entities_api.routers.coding_capabilities_router import (
    router as coding_capabilities_router,
)
from src.api.entities_api.routers.coding_credentials_router import (
    router as coding_credentials_router,
)
from src.api.entities_api.routers.files_router import router as files_router
from src.api.entities_api.routers.git_links_router import router as git_links_router
from src.api.entities_api.routers.git_repositories_router import (
    router as git_repositories_router,
)
from src.api.entities_api.routers.inference_router import router as inference_router
from src.api.entities_api.routers.mcp_router import router as mcp_router
from src.api.entities_api.routers.memories_router import router as memories_router
from src.api.entities_api.routers.messages_router import router as messages_router
from src.api.entities_api.routers.provider_keys_router import (
    router as provider_keys_router,
)
from src.api.entities_api.routers.routers import router as health_router
from src.api.entities_api.routers.runs_router import router as runs_router
from src.api.entities_api.routers.sandbox_auth_router import (
    router as sandbox_auth_router,
)
from src.api.entities_api.routers.sandbox_billing_router import (
    router as sandbox_billing_router,
)
from src.api.entities_api.routers.scratchpads_router import router as scratchpads_router
from src.api.entities_api.routers.threads_router import router as threads_router
from src.api.entities_api.routers.tool_invocations_router import (
    router as tool_invocations_router,
)
from src.api.entities_api.routers.tools_router import router as tools_router
from src.api.entities_api.routers.usage_router import router as usage_router
from src.api.entities_api.routers.users_router import router as users_router
from src.api.entities_api.routers.vectors_router import router as vectors_router
from src.api.entities_api.routers.workspaces_router import router as workspaces_router

api_router = APIRouter()


api_router.include_router(health_router, tags=["Health"])
api_router.include_router(inference_router, tags=["Inference"])
api_router.include_router(threads_router, tags=["Threads"])
api_router.include_router(workspaces_router, tags=["Coding workspaces"])
api_router.include_router(git_links_router, tags=["Git links"])
api_router.include_router(git_repositories_router, tags=["Git repositories"])
api_router.include_router(
    coding_credentials_router, tags=["Coding network credentials"]
)
api_router.include_router(coding_capabilities_router, tags=["Coding capabilities"])
api_router.include_router(scratchpads_router, tags=["Scratchpads"])
api_router.include_router(memories_router, tags=["Memory"])
api_router.include_router(users_router, tags=["Users"])
api_router.include_router(runs_router, tags=["Runs"])
api_router.include_router(usage_router)
api_router.include_router(tool_invocations_router)
api_router.include_router(sandbox_billing_router)
api_router.include_router(assistants_router, tags=["Assistants"])
api_router.include_router(messages_router, tags=["Messages"])
api_router.include_router(mcp_router)
api_router.include_router(provider_keys_router)
api_router.include_router(actions_router, tags=["Actions"])
api_router.include_router(files_router, tags=["Files"])
api_router.include_router(vectors_router, tags=["Vector Stores"])
api_router.include_router(api_key_router, tags=["API Keys"])
api_router.include_router(auth_router)  # no prefix - mounts at /v1/auth/validate-key

api_router.include_router(admin_router, tags=["Admin"])
api_router.include_router(tools_router, tags=["Tools: Web Browsing"])
api_router.include_router(
    sandbox_auth_router,
    tags=["Tools: Sandbox Authorization"],
)
