"""Token-scoped HTTP client for platform-managed vector ingestion and search."""

import asyncio
import math
import mimetypes
import os
import time
from pathlib import Path
from typing import Any, Optional, Union

import httpx
from dotenv import load_dotenv
from projectdavid_common import UtilsInterface, ValidationInterface

load_dotenv()

DEFAULT_EMBEDDING_MODEL = (
    "microsoft/harrier-oss-v1-0.6b" "@f9b9dc8d367d443f2479d27aa5d8d2850c0774ee"
)
DEFAULT_VECTOR_SIZE = 1024


class VectorStoreClientError(Exception):
    """Raised on a vector API or ingestion lifecycle failure."""


class NativeVectorStoreRead(ValidationInterface.VectorStoreRead):
    embedding_model: Optional[str] = None


class NativeAttachmentRead(ValidationInterface.VectorStoreFileRead):
    source_file_id: Optional[str] = None
    indexed_chunk_count: Optional[int] = None
    attempt_count: int = 0
    source_available: Optional[bool] = None


def summarize_hits(query: str, hits: list[dict[str, Any]]) -> str:
    lines = [
        f"• {((hit.get('meta_data') or hit.get('metadata') or {}).get('file_name', 'Unknown file'))} "
        f"(score {hit['score']:.2f})"
        for hit in hits
    ]
    return f"Top files for **{query}**:\n" + "\n".join(lines)


class VectorStoreClient:
    """Native vector operations; no local extraction, embeddings or Qdrant access."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
    ):
        self.base_url = (
            base_url or os.getenv("PROJECTDAVID_BASE_URL") or os.getenv("BASE_URL", "")
        ).rstrip("/")
        self.api_key = api_key or os.getenv("API_KEY")
        if not self.base_url:
            raise VectorStoreClientError("BASE_URL is required.")
        self._base_headers = {"X-API-Key": self.api_key} if self.api_key else {}
        self.identifier_service = UtilsInterface.IdentifierService()
        self._sync_api_client = httpx.Client(
            base_url=self.base_url, headers=self._base_headers, timeout=30.0
        )

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        await self.aclose()

    def close(self):
        self._sync_api_client.close()

    async def aclose(self):
        await asyncio.to_thread(self.close)

    @staticmethod
    def _parse_response(response: httpx.Response):
        try:
            response.raise_for_status()
            return None if response.status_code == 204 else response.json()
        except httpx.HTTPStatusError as exc:
            raise VectorStoreClientError(
                f"API {response.status_code}: {response.text}"
            ) from exc
        except ValueError as exc:
            raise VectorStoreClientError("Invalid API response") from exc

    async def _request(self, method: str, url: str, **kwargs):
        # Never replay a mutation when the server may have committed it.
        retries = 3 if method.upper() == "GET" else 1
        timeout = kwargs.pop("timeout", 30.0)
        for attempt in range(retries):
            try:
                async with httpx.AsyncClient(
                    base_url=self.base_url,
                    headers=self._base_headers,
                    timeout=timeout,
                ) as client:
                    response = await client.request(method, url, **kwargs)
                if response.status_code >= 500 and attempt + 1 < retries:
                    await asyncio.sleep(2**attempt)
                    continue
                return self._parse_response(response)
            except httpx.TransportError as exc:
                if attempt + 1 == retries:
                    raise VectorStoreClientError(str(exc)) from exc
                await asyncio.sleep(2**attempt)
        raise VectorStoreClientError("Request failed after retries")

    def _run_sync(self, coro):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        coro.close()
        raise VectorStoreClientError("Sync call inside running loop")

    async def _create_store(
        self, name, vector_size, distance_metric, config, embedding_model, owner_id=None
    ):
        if not embedding_model:
            raise ValueError("A native embedding model is required")
        payload = {
            "shared_id": self.identifier_service.generate_vector_id(),
            "name": name,
            "vector_size": vector_size,
            "distance_metric": distance_metric.upper(),
            "config": config or {},
            "embedding_model": embedding_model,
        }
        kwargs = {"params": {"owner_id": owner_id}} if owner_id is not None else {}
        response = await self._request(
            "POST", "/v1/vector-stores", json=payload, **kwargs
        )
        return NativeVectorStoreRead.model_validate(response)

    def create_vector_store(
        self,
        name: str,
        *,
        vector_size: int = DEFAULT_VECTOR_SIZE,
        distance_metric: str = "COSINE",
        config: Optional[dict[str, Any]] = None,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    ) -> NativeVectorStoreRead:
        return self._run_sync(
            self._create_store(
                name, vector_size, distance_metric, config, embedding_model
            )
        )

    def create_vector_store_for_user(
        self,
        owner_id: str,
        name: str,
        *,
        vector_size: int = DEFAULT_VECTOR_SIZE,
        distance_metric: str = "COSINE",
        config: Optional[dict[str, Any]] = None,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    ) -> NativeVectorStoreRead:
        """Admin-only creation on behalf of another user."""
        return self._run_sync(
            self._create_store(
                name, vector_size, distance_metric, config, embedding_model, owner_id
            )
        )

    async def _list_stores(self, owner_id=None):
        if owner_id is None:
            response = await self._request("GET", "/v1/vector-stores")
        else:
            response = await self._request(
                "GET", "/v1/vector-stores/admin/by-user", params={"owner_id": owner_id}
            )
        return [NativeVectorStoreRead.model_validate(item) for item in response]

    def list_my_vector_stores(self) -> list[NativeVectorStoreRead]:
        return self._run_sync(self._list_stores())

    def get_stores_by_user(self, _user_id: str) -> list[NativeVectorStoreRead]:
        return self._run_sync(self._list_stores(_user_id))

    def retrieve_vector_store_sync(self, vector_store_id: str) -> NativeVectorStoreRead:
        response = self._sync_api_client.get(f"/v1/vector-stores/{vector_store_id}")
        return NativeVectorStoreRead.model_validate(self._parse_response(response))

    def get_or_create_file_search_store(self, user_id: Optional[str] = None) -> str:
        stores = (
            self.list_my_vector_stores()
            if user_id is None
            else self.get_stores_by_user(user_id)
        )
        compatible = [
            store
            for store in stores
            if store.name == "file_search"
            and store.embedding_model == DEFAULT_EMBEDDING_MODEL
            and store.vector_size == DEFAULT_VECTOR_SIZE
            and store.distance_metric.upper() == "COSINE"
        ]
        if compatible:
            return min(compatible, key=lambda store: store.created_at or 0).id
        if user_id is None:
            return self.create_vector_store("file_search").id
        return self.create_vector_store_for_user(user_id, "file_search").id

    async def _attach_file(self, vector_store_id, source_file_id):
        response = await self._request(
            "POST",
            f"/v1/vector-stores/{vector_store_id}/files",
            json={"source_file_id": source_file_id},
        )
        return NativeAttachmentRead.model_validate(response)

    def attach_file(
        self, vector_store_id: str, source_file_id: str
    ) -> NativeAttachmentRead:
        """Admit an existing uploaded source; return its server-managed association."""
        return self._run_sync(self._attach_file(vector_store_id, source_file_id))

    async def _upload_and_attach(self, vector_store_id, path):
        mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with path.open("rb") as source:
            uploaded = await self._request(
                "POST",
                "/v1/uploads",
                data={"purpose": "assistants"},
                files={"file": (path.name, source, mime_type)},
                timeout=180.0,
            )
        source_id = uploaded["id"]
        try:
            return await self._attach_file(vector_store_id, source_id)
        except Exception as exc:
            raise VectorStoreClientError(
                f"Source uploaded as {source_id}; attachment not confirmed: {exc}"
            ) from exc

    def add_file_to_vector_store(
        self, vector_store_id: str, file_path: Union[str, Path]
    ) -> NativeAttachmentRead:
        """Upload original bytes and admit ingestion; does not wait for indexing."""
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")
        return self._run_sync(self._upload_and_attach(vector_store_id, path))

    async def _retrieve_attachment(self, vector_store_id, association_id):
        response = await self._request(
            "GET", f"/v1/vector-stores/{vector_store_id}/files/{association_id}"
        )
        return NativeAttachmentRead.model_validate(response)

    def retrieve_vector_store_file(
        self, vector_store_id: str, association_id: str
    ) -> NativeAttachmentRead:
        return self._run_sync(
            self._retrieve_attachment(vector_store_id, association_id)
        )

    async def _list_files(self, vector_store_id):
        response = await self._request(
            "GET", f"/v1/vector-stores/{vector_store_id}/files"
        )
        return [NativeAttachmentRead.model_validate(item) for item in response]

    def list_store_files(self, vector_store_id: str) -> list[NativeAttachmentRead]:
        return self._run_sync(self._list_files(vector_store_id))

    def wait_for_ingestion(
        self,
        vector_store_id: str,
        association_id: str,
        *,
        timeout: float = 900.0,
        poll_interval: float = 3.0,
    ) -> NativeAttachmentRead:
        """Poll until the server reports completion, failure, or the polling deadline."""
        if not all(math.isfinite(v) and v > 0 for v in (timeout, poll_interval)):
            raise ValueError("timeout and poll_interval must be finite and positive")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            attachment = self.retrieve_vector_store_file(
                vector_store_id, association_id
            )
            status = getattr(attachment.status, "value", attachment.status)
            if status == "completed":
                return attachment
            if status in {"failed", "cancelled", "deleted", "expired"}:
                raise VectorStoreClientError(
                    f"Ingestion {association_id}: {status}; {getattr(attachment, 'error_message', None) or ''}"
                )
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(poll_interval, remaining))
        raise TimeoutError(
            f"Ingestion {association_id} did not complete within {timeout}s"
        )

    def search_vector_store(
        self,
        vector_store_id: str,
        query_text: str,
        top_k: int = 5,
        filters: Optional[dict[str, Any]] = None,
        *,
        score_threshold: float = 0.0,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        return self._run_sync(
            self._request(
                "POST",
                f"/v1/vector-stores/{vector_store_id}/search",
                json={
                    "query_text": query_text,
                    "top_k": top_k,
                    "filters": filters,
                    "score_threshold": score_threshold,
                    "offset": offset,
                },
                timeout=180.0,
            )
        )

    def delete_file_from_vector_store(self, vector_store_id: str, association_id: str):
        """Detach by association ID, never by local path; retain the source file."""
        self._run_sync(
            self._request(
                "DELETE", f"/v1/vector-stores/{vector_store_id}/files/{association_id}"
            )
        )
        return {
            "vector_store_id": vector_store_id,
            "association_id": association_id,
            "status": "deleted",
        }

    def delete_vector_store(self, vector_store_id: str, permanent: bool = False):
        self._run_sync(
            self._request(
                "DELETE",
                f"/v1/vector-stores/{vector_store_id}",
                params={"permanent": permanent},
            )
        )
        return {
            "vector_store_id": vector_store_id,
            "status": "deleted",
            "permanent": permanent,
        }
