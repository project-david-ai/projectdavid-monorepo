# src/projectdavid/clients/assistants.py
import time
from typing import Any, Dict, List, Optional, Union

import httpx
from dotenv import load_dotenv
from projectdavid_common import UtilsInterface, ValidationInterface
from projectdavid_common.constants.platform import TOOLS_ID_MAP
from projectdavid_common.constants.timeouts import DEFAULT_TIMEOUT  # noqa: F401
from pydantic import ValidationError

from projectdavid.clients.base_client import BaseAPIClient
from projectdavid.clients.vectors import VectorStoreClient

ent_validator = ValidationInterface()

# Load environment variables
load_dotenv()
logging_utility = UtilsInterface.LoggingUtility()


class AssistantsClientError(Exception):
    """Custom exception for AssistantsClient errors."""


class AssistantsClient(BaseAPIClient):
    # ------------------------------------------------------------------ #
    #  INIT / SESSION
    # ------------------------------------------------------------------ #
    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: float = 60.0,
        connect_timeout: float = 10.0,
        read_timeout: float = 30.0,
        write_timeout: float = 30.0,
    ):
        super().__init__(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
            connect_timeout=connect_timeout,
            read_timeout=read_timeout,
            write_timeout=write_timeout,
        )
        logging_utility.info("AssistantsClient ready at: %s", self.base_url)

    def close(self):
        self.client.close()

    # ------------------------------------------------------------------ #
    #  INTERNAL HELPERS
    # ------------------------------------------------------------------ #
    def _collect_vector_store_ids(
        self,
        tools: Optional[List[Dict[str, Any]]],
        tool_resources: Optional[Dict[str, Dict[str, Any]]],
    ) -> List[str]:
        """
        Return a de-duplicated, ordered list of vector_store_ids found in:
          • tools[*]['vector_store_ids']
          • tool_resources['file_search']['vector_store_ids']
        """
        ids: List[str] = []

        if tools:
            for cfg in tools:
                ids.extend(cfg.get("vector_store_ids", []))

        if tool_resources:
            fs_res = tool_resources.get("file_search", {})
            ids.extend(fs_res.get("vector_store_ids", []))

        # preserve source-order but drop dupes
        seen: set = set()
        ordered_unique: List[str] = []
        for i in ids:
            if i not in seen:
                seen.add(i)
                ordered_unique.append(i)
        return ordered_unique

    @staticmethod
    def _parse_response(response: httpx.Response) -> Any:
        try:
            return response.json()
        except httpx.DecodingError:
            logging_utility.error("Failed to decode JSON response: %s", response.text)
            raise AssistantsClientError("Invalid JSON response from API.")

    def _request_with_retries(self, method: str, url: str, **kwargs) -> httpx.Response:
        retries = 3
        for attempt in range(retries):
            try:
                resp = self.client.request(method, url, **kwargs)
                resp.raise_for_status()
                return resp
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in {500, 503} and attempt < retries - 1:
                    logging_utility.warning(
                        "Retrying request due to server error (attempt %d)", attempt + 1
                    )
                    time.sleep(2**attempt)
                else:
                    raise

        raise AssistantsClientError(f"Request failed after {retries} retries")

    # ------------------------------------------------------------------ #
    #  CRUD
    # ------------------------------------------------------------------ #
    def bootstrap_playground_assistant(
        self, *, model: str
    ) -> ent_validator.AssistantRead:
        """Return Core's protected Playground Assistant for the authenticated owner.

        Requires a protected service credential. Core owns identity and idempotency;
        authorization failures propagate without falling back to ordinary creation.
        """
        request = ent_validator.PlaygroundBootstrapRequest(model=model)
        response = self._request_with_retries(
            "POST",
            "/v1/assistants/playground/bootstrap",
            json=request.model_dump(),
        )
        return ent_validator.AssistantRead(**self._parse_response(response))

    def create_assistant(
        self,
        *,
        model: str = "",
        name: str = "",
        description: str = "",
        instructions: str = "",
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_resources: Optional[Dict[str, Dict[str, Any]]] = None,
        meta_data: Optional[Dict[str, Any]] = None,
        top_p: float = 1.0,
        temperature: float = 1.0,
        response_format: str = "auto",
        max_tokens: Optional[int] = None,  # ← ADDED
        reasoning_effort: Optional[Union[str, ent_validator.ReasoningEffort]] = None,
        # --- Agentic Parameters (Level 3) ---
        max_turns: int = 1,
        agent_mode: bool = False,
        web_access: bool = False,
        deep_research: bool = False,
        engineer: bool = False,
        decision_telemetry: bool = False,
        # ------------------------------
        assistant_id: Optional[str] = None,
    ) -> ent_validator.AssistantRead:
        """
        Create an assistant and automatically:

        • associate legacy DB tools
        • attach vector stores referenced by file-search tools/resources
        """
        assistant_data = {
            "id": assistant_id,
            "name": name,
            "description": description,
            "model": model,
            "instructions": instructions,
            "tools": tools,
            "tool_resources": tool_resources,
            "meta_data": meta_data,
            "top_p": top_p,
            "temperature": temperature,
            "response_format": response_format,
            "max_tokens": max_tokens,  # ← ADDED
            "reasoning_effort": reasoning_effort,
            "max_turns": max_turns,
            "agent_mode": agent_mode,
            "web_access": web_access,
            "deep_research": deep_research,
            "engineer": engineer,
            "decision_telemetry": decision_telemetry,
        }

        try:
            # ── 1. validate & POST ──────────────────────────────────────
            validated = ent_validator.AssistantCreate(**assistant_data)
            logging_utility.info("Creating assistant name=%s model=%s", name, model)

            resp = self._request_with_retries(
                "POST", "/v1/assistants", json=validated.model_dump(mode="json")
            )
            created = self._parse_response(resp)
            validated_resp = ent_validator.AssistantRead(**created)
            assistant_id = validated_resp.id
            logging_utility.info("Assistant created with id=%s", assistant_id)

            # ── 2. attach any referenced vector stores ─────────────────
            vs_ids = self._collect_vector_store_ids(tools, tool_resources)
            if vs_ids:
                vectors_client = VectorStoreClient(
                    base_url=self.base_url, api_key=self.api_key
                )
                for vs_id in vs_ids:
                    try:
                        vectors_client.attach_vector_store_to_assistant(
                            vector_store_id=vs_id, assistant_id=assistant_id
                        )
                        logging_utility.info("→ attached vector_store %s", vs_id)
                    except Exception as err:
                        logging_utility.warning(
                            "Vector-store attach failed (%s → %s): %s",
                            vs_id,
                            assistant_id,
                            err,
                        )

            return validated_resp

        except ValidationError as e:
            logging_utility.error("Validation error: %s", e.json())
            raise AssistantsClientError(f"Validation error: {e}") from e

    def retrieve_assistant(self, assistant_id: str) -> ent_validator.AssistantRead:
        logging_utility.info("Retrieving assistant id=%s", assistant_id)
        try:
            resp = self._request_with_retries("GET", f"/v1/assistants/{assistant_id}")
            data = self._parse_response(resp)
            return ent_validator.AssistantRead(**data)
        except ValidationError as e:
            logging_utility.error("Validation error: %s", e.json())
            raise AssistantsClientError(f"Validation error: {e}") from e

    def update_assistant(
        self, assistant_id: str, **updates
    ) -> ent_validator.AssistantRead:
        """
        Update an assistant.
        Supported kwargs include: model, name, instructions, tools,
        reasoning_effort, agent_mode, web_access, deep_research, engineer, etc.
        """
        logging_utility.info("Updating assistant id=%s", assistant_id)

        # Never allow primary key overwrite
        updates.pop("id", None)
        updates.pop("assistant_id", None)

        try:
            validated_updates = ent_validator.AssistantUpdate(**updates)
            resp = self._request_with_retries(
                "PUT",
                f"/v1/assistants/{assistant_id}",
                json=validated_updates.model_dump(mode="json", exclude_unset=True),
            )
            data = self._parse_response(resp)
            return ent_validator.AssistantRead(**data)
        except ValidationError as e:
            logging_utility.error("Validation error: %s", e.json())
            raise AssistantsClientError(f"Validation error: {e}") from e

    # ------------------------------------------------------------------ #
    #  LIST
    # ------------------------------------------------------------------ #
    def list(self) -> List[ent_validator.AssistantRead]:
        """Return every assistant owned by *this* API key."""
        logging_utility.info("Listing assistants")
        resp = self._request_with_retries("GET", "/v1/assistants")
        raw = self._parse_response(resp)
        return [ent_validator.AssistantRead(**a) for a in raw]

    def list_assistants(self) -> List[ent_validator.AssistantRead]:
        """
        Alias for :meth:`list` — mirrors the name expected by the
        compliance test suite and any callers that use the explicit name.
        """
        return self.list()

    # ------------------------------------------------------------------ #
    #  USER ASSOCIATIONS
    # ------------------------------------------------------------------ #
    def associate_assistant_with_user(
        self, user_id: str, assistant_id: str
    ) -> Dict[str, Any]:
        logging_utility.info("Link assistant %s → user %s", assistant_id, user_id)
        self._request_with_retries(
            "POST", f"/v1/users/{user_id}/assistants/{assistant_id}"
        )
        return {"message": "Assistant associated with user successfully"}

    def disassociate_assistant_from_user(
        self, user_id: str, assistant_id: str
    ) -> Dict[str, Any]:
        logging_utility.info("Unlink assistant %s ← user %s", assistant_id, user_id)
        self._request_with_retries(
            "DELETE", f"/v1/users/{user_id}/assistants/{assistant_id}"
        )
        return {"message": "Assistant disassociated from user successfully"}

    def delete_assistant(
        self, assistant_id: str, permanent: bool = False
    ) -> Dict[str, Any]:
        """
        Delete an assistant.

        :param assistant_id: The ID of the assistant.
        :param permanent:
            If False (default): Soft delete (recoverable).
            If True: Hard delete (irreversible/GDPR).
        """
        action = "PERMANENTLY" if permanent else "soft"
        logging_utility.info("%s deleting assistant id=%s", action, assistant_id)

        resp = self._request_with_retries(
            "DELETE", f"/v1/assistants/{assistant_id}", params={"permanent": permanent}
        )

        if resp.status_code == 204:
            return {
                "id": assistant_id,
                "deleted": True,
                "permanent": permanent,
                "object": "assistant.deleted",
            }

        return self._parse_response(resp)
