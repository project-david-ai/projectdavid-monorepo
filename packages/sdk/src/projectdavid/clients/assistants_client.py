# src/projectdavid/clients/assistants.py
import logging
import time
from typing import Any, Dict, List, Literal, Optional, Union

import httpx
from dotenv import load_dotenv
from projectdavid_common import ValidationInterface
from projectdavid_common.constants.timeouts import DEFAULT_TIMEOUT  # noqa: F401
from pydantic import ValidationError

from projectdavid.clients.base_client import BaseAPIClient

ent_validator = ValidationInterface()

# Load environment variables
load_dotenv()
logging_utility = logging.getLogger(__name__)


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
    @staticmethod
    def _parse_response(response: httpx.Response) -> Any:
        try:
            return response.json()
        except httpx.DecodingError:
            logging_utility.error(
                "HTTP %d with %d characters that are no JSON",
                response.status_code,
                len(response.text),
            )
            raise AssistantsClientError("Invalid JSON response from API.")

    def _request_with_retries(self, method: str, url: str, **kwargs) -> httpx.Response:
        retries = 3
        for attempt in range(retries):
            try:
                resp = self.client.request(method, url, **kwargs)
                resp.raise_for_status()
                return resp
            except httpx.HTTPStatusError as exc:
                # 429: too many requests came at once, and nothing was done with this one.
                if (
                    exc.response.status_code in {429, 500, 503}
                    and attempt < retries - 1
                ):
                    logging_utility.warning(
                        "Retrying request after status %d (attempt %d)",
                        exc.response.status_code,
                        attempt + 1,
                    )
                    time.sleep(2**attempt)
                else:
                    raise

        raise AssistantsClientError(f"Request failed after {retries} retries")

    # ------------------------------------------------------------------ #
    #  CRUD
    # ------------------------------------------------------------------ #
    def bootstrap_playground_assistant(
        self, *, model: str, kind: Literal["chat", "coding"] = "chat"
    ) -> ent_validator.AssistantRead:
        """Return Core's protected Playground Assistant for the authenticated owner.

        ``kind`` says which of the owner's two: the one of the Playground's chat, or the
        one of its coding tasks. Requires a protected service credential. Core owns
        identity and idempotency; authorization failures propagate without falling back
        to ordinary creation.
        """
        # A Core or a projectdavid_common from before there were two kinds refuses the
        # field, and needs none for the chat's.
        named = {} if kind == "chat" else {"kind": kind}
        request = ent_validator.PlaygroundBootstrapRequest(model=model, **named)
        response = self._request_with_retries(
            "POST",
            "/v1/assistants/playground/bootstrap",
            json=request.model_dump(exclude_defaults=True),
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

            # Core links the vector stores of ``tool_resources`` when it creates the Assistant.
            return validated_resp

        except ValidationError as e:
            logging_utility.error("Validation error: %s", e.json(include_input=False))
            raise AssistantsClientError(f"Validation error: {e}") from e

    def retrieve_assistant(self, assistant_id: str) -> ent_validator.AssistantRead:
        logging_utility.info("Retrieving assistant id=%s", assistant_id)
        try:
            resp = self._request_with_retries("GET", f"/v1/assistants/{assistant_id}")
            data = self._parse_response(resp)
            return ent_validator.AssistantRead(**data)
        except ValidationError as e:
            logging_utility.error("Validation error: %s", e.json(include_input=False))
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
            logging_utility.error("Validation error: %s", e.json(include_input=False))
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
