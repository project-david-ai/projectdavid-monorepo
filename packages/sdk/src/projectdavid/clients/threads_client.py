#! projectdavid/clients/threads_client.py
import logging
from typing import Any, Dict, List, Optional

import httpx
from dotenv import load_dotenv
from projectdavid_common import ValidationInterface
from pydantic import ValidationError

from projectdavid.clients.base_client import BaseAPIClient, loggable

load_dotenv()
validator = ValidationInterface()
logging_utility = logging.getLogger(__name__)


class ThreadsClient(BaseAPIClient):
    def __init__(self, base_url: Optional[str] = None, api_key: Optional[str] = None):
        super().__init__(base_url=base_url, api_key=api_key)
        logging_utility.info(
            "ThreadsClient initialized with base_url: %s", self.base_url
        )

    def create_user(self, name: str) -> validator.UserRead:
        logging_utility.info("Creating a user")
        user_data = validator.UserCreate(name=name).model_dump()
        try:
            response = self.client.post("/v1/users", json=user_data)
            response.raise_for_status()
            created_user = response.json()
            return validator.UserRead(**created_user)
        except ValidationError as e:
            logging_utility.error("Validation error: %s", e.json(include_input=False))
            raise ValueError(f"Validation error: {e}")
        except httpx.HTTPStatusError as e:
            logging_utility.error("HTTP error occurred while creating user: %s", str(e))
            raise
        except Exception as e:
            logging_utility.error("Unexpected error creating user: %s", str(e))
            raise

    def create_thread(
        self,
        participant_ids: Optional[List[str]] = None,
        meta_data: Optional[Dict[str, Any]] = None,
        *,
        end_user: Optional[str] = None,
    ) -> validator.ThreadRead:
        """
        Create a new conversation thread.

        Parameters
        ----------
        participant_ids:
            Optional list of participant IDs. If **None** (or an empty list) the
            back‑end will default to *“the authenticated user only”*.
        meta_data:
            Arbitrary key/value metadata to attach to the thread.
        end_user:
            The end user of your app that this thread serves (stored as
            ``meta_data["end_user"]``). An agent with memory keeps notes apart for
            each end user, and has none in a thread that names no one.
        """
        meta_data = meta_data or {}
        if end_user is not None:
            if meta_data.get("end_user", end_user) != end_user:
                raise ValueError("end_user and meta_data['end_user'] name two people.")
            meta_data = {**meta_data, "end_user": end_user}

        payload = validator.ThreadCreate(
            participant_ids=participant_ids or None,  # ✨ schema wants None, not []
            meta_data=meta_data,
        ).model_dump(exclude_none=True)

        logging_utility.info(
            "Creating thread (participants=%s)",
            "default-user" if not participant_ids else len(participant_ids),
        )

        try:
            resp = self.client.post("/v1/threads", json=payload)
            resp.raise_for_status()
            return validator.ThreadRead.model_validate(resp.json())

        except ValidationError as ve:
            logging_utility.error(
                "ThreadCreate validation failed: %s", ve.json(include_input=False)
            )
            raise ValueError(f"Validation error when creating thread: {ve}") from ve

        except httpx.HTTPStatusError as he:
            logging_utility.error(
                "HTTP %d while creating thread: %s",
                he.response.status_code,
                he.response.text,
            )
            raise

        except Exception as exc:
            logging_utility.exception("Unexpected error creating thread")
            raise

    def retrieve_thread(self, thread_id: str) -> validator.ThreadRead:
        logging_utility.info("Retrieving thread with id: %s", thread_id)
        try:
            response = self.client.get(f"/v1/threads/{thread_id}")
            response.raise_for_status()
            thread = response.json()
            return validator.ThreadRead(**thread)
        except ValidationError as e:
            logging_utility.error("Validation error: %s", e.json(include_input=False))
            raise ValueError(f"Validation error: {e}")
        except httpx.HTTPStatusError as e:
            logging_utility.error("HTTP error retrieving thread: %s", str(e))
            raise
        except Exception as e:
            logging_utility.error("Unexpected error retrieving thread: %s", str(e))
            raise

    def update_thread(
        self,
        thread_id: str,
        *,
        participant_ids: Optional[List[str]] = None,
        meta_data: Optional[Dict[str, Any]] = None,
        tool_resources: Optional[Dict[str, Any]] = None,
    ) -> validator.ThreadReadDetailed:
        logging_utility.info("Updating thread with id: %s", thread_id)
        try:
            validated_updates = validator.ThreadUpdate(
                participant_ids=participant_ids,
                meta_data=meta_data,
                tool_resources=tool_resources,
            )

            response = self.client.put(
                f"/v1/threads/{thread_id}",
                json=validated_updates.model_dump(),
            )
            response.raise_for_status()
            updated_thread = response.json()
            return validator.ThreadReadDetailed(**updated_thread)

        except httpx.HTTPStatusError as e:
            logging_utility.error("HTTP error updating thread: %s", str(e))
            raise
        except Exception as e:
            logging_utility.error("Unexpected error updating thread: %s", loggable(e))
            raise

    def update_thread_metadata(
        self, thread_id: str, new_metadata: Dict[str, Any]
    ) -> validator.ThreadRead:
        try:
            response = self.client.put(
                f"/v1/threads/{thread_id}/metadata",
                json=new_metadata,
            )
            response.raise_for_status()
            return validator.ThreadRead.model_validate(response.json())
        except httpx.HTTPStatusError as e:
            logging_utility.error(
                "HTTP error updating thread metadata: %d %s",
                e.response.status_code,
                e.response.text,
            )
            raise
        except Exception as e:
            logging_utility.error("Error updating thread metadata: %s", loggable(e))
            raise

    def list_threads(
        self,
        user_id: str,
        limit: Optional[int] = None,
        after: Optional[str] = None,
        include_shared: bool = False,
    ) -> List[str]:
        """The user's thread ids, the newest first: at most ``limit`` of them (10000 by
        default), from behind the thread ``after``. The list holds the threads the user
        owns; ``include_shared`` adds those that others share with the user."""
        logging_utility.info("Listing threads for user: %s", user_id)
        page = {k: v for k, v in (("limit", limit), ("after", after)) if v is not None}
        if include_shared:
            page["include_shared"] = True
        try:
            response = self.client.get(
                f"/v1/threads/user/{user_id}", params=page or None
            )
            response.raise_for_status()
            # backend returns JSON array directly, e.g. ["t1","t2"]
            return response.json()
        except httpx.HTTPStatusError as e:
            logging_utility.error(
                "HTTP error listing threads: %d %s",
                e.response.status_code,
                e.response.text,
            )
            if e.response.status_code == 404:
                # no threads yet
                return []
            raise
        except Exception as e:
            logging_utility.error("Unexpected error listing threads: %s", loggable(e))
            raise

    def list_thread_records(
        self, user_id: str, include_shared: bool = False
    ) -> List[validator.ThreadRead]:
        """List ordinary thread records without changing ``list_threads``."""
        logging_utility.info("Listing thread records for user: %s", user_id)
        shared = {"include_shared": True} if include_shared else None
        try:
            response = self.client.get(
                f"/v1/threads/user/{user_id}/records", params=shared
            )
            response.raise_for_status()
            return [
                validator.ThreadRead.model_validate(record)
                for record in response.json()
            ]
        except httpx.HTTPStatusError as e:
            logging_utility.error(
                "HTTP error listing thread records: %d %s",
                e.response.status_code,
                e.response.text,
            )
            if e.response.status_code == 404:
                return []
            raise
        except Exception as e:
            logging_utility.error(
                "Unexpected error listing thread records: %s",
                loggable(e),
            )
            raise

    def delete_thread(self, thread_id: str) -> validator.ThreadDeleted | None:
        """
        Delete a thread.
        ▶ On success:  returns ThreadDeleted(id=…, object='thread.deleted', deleted=True)
        ▶ If not found: returns None
        """
        logging_utility.info("Deleting thread with id: %s", thread_id)

        try:
            resp = self.client.delete(f"/v1/threads/{thread_id}")
            resp.raise_for_status()  # 2xx → OK
            return validator.ThreadDeleted(**resp.json())  # ← parse envelope
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None  # thread not found
            logging_utility.error("HTTP error deleting thread: %s", e)
            raise
        except Exception as e:
            logging_utility.error("Unexpected error deleting thread: %s", loggable(e))
            raise
