"""Read-only inference usage; the API is the sole accounting authority."""

from typing import Optional
from urllib.parse import quote

from projectdavid_common.schemas.usage_schema import (
    UsageAttempt,
    UsageAttemptPage,
    UsageGroupBy,
    UsageSummary,
)

from projectdavid.clients.base_client import BaseAPIClient


class UsageClient(BaseAPIClient):
    """Read recorded inference usage for the authenticated tenant."""

    def summary(
        self,
        *,
        start_us: Optional[int] = None,
        end_us: Optional[int] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        assistant_id: Optional[str] = None,
        thread_id: Optional[str] = None,
        run_id: Optional[str] = None,
        provider_key_id: Optional[str] = None,
        group_by: Optional[UsageGroupBy] = None,
    ) -> UsageSummary:
        """Aggregate recorded attempts; timestamps are UTC Unix microseconds.

        start_us is inclusive, end_us exclusive. Model filters refer to the
        requested model and assistant filters to the effective executing
        assistant. A Run filter includes direct and verified root attribution.
        Top-level counts are provider observations; estimates remain separate.
        """
        params = {
            "start_us": start_us,
            "end_us": end_us,
            "provider": provider,
            "model": model,
            "assistant_id": assistant_id,
            "thread_id": thread_id,
            "run_id": run_id,
            "provider_key_id": provider_key_id,
            "group_by": group_by,
        }
        response = self.client.get(
            "/v1/usage", params={k: v for k, v in params.items() if v is not None}
        )
        response.raise_for_status()
        return UsageSummary.model_validate(response.json())

    def list_attempts(
        self,
        *,
        start_us: Optional[int] = None,
        end_us: Optional[int] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        assistant_id: Optional[str] = None,
        thread_id: Optional[str] = None,
        run_id: Optional[str] = None,
        provider_key_id: Optional[str] = None,
        limit: int = 50,
        after: Optional[str] = None,
    ) -> UsageAttemptPage:
        """Read a page of attempts, newest reservations first.

        Pass next_cursor as after with the same filters for the next page.
        Time bounds and identity filters have the same meaning as summary().
        """
        params = {
            "start_us": start_us,
            "end_us": end_us,
            "provider": provider,
            "model": model,
            "assistant_id": assistant_id,
            "thread_id": thread_id,
            "run_id": run_id,
            "provider_key_id": provider_key_id,
            "limit": limit,
            "after": after,
        }
        response = self.client.get(
            "/v1/usage/attempts",
            params={k: v for k, v in params.items() if v is not None},
        )
        response.raise_for_status()
        return UsageAttemptPage.model_validate(response.json())

    def retrieve_attempt(self, attempt_id: str) -> UsageAttempt:
        """Read one owned attempt; propagate HTTP and schema validation errors."""
        if (
            not isinstance(attempt_id, str)
            or not attempt_id
            or attempt_id in (".", "..")
            or "/" in attempt_id
            or "\\" in attempt_id
        ):
            raise ValueError("attempt_id must be a nonempty single path segment")
        response = self.client.get(f"/v1/usage/attempts/{quote(attempt_id, safe='')}")
        response.raise_for_status()
        return UsageAttempt.model_validate(response.json())
