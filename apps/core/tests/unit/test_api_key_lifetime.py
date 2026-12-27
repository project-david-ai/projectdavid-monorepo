"""A key's lifetime has a stated bound (spec 002 T028)."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from projectdavid_common.schemas.api_key_schemas import ApiKeyCreateRequest
from pydantic import ValidationError

from src.api.entities_api.services.api_key_service import (
    MAX_KEY_LIFETIME_DAYS,
    ApiKeyService,
)


def test_the_longest_lifetime_is_accepted_and_one_day_more_is_not():
    assert ApiKeyCreateRequest(expires_in_days=MAX_KEY_LIFETIME_DAYS)
    for days in (MAX_KEY_LIFETIME_DAYS + 1, 10**9, 0):
        with pytest.raises(ValidationError):
            ApiKeyCreateRequest(expires_in_days=days)


@pytest.mark.parametrize("days", [MAX_KEY_LIFETIME_DAYS + 1, 10**9, 0])
def test_core_refuses_a_lifetime_outside_the_bound_before_it_writes(days):
    """An older release of the shared package lets any number through."""
    db = MagicMock()

    with pytest.raises(HTTPException) as refused:
        ApiKeyService(db).create_key("user_1", expires_in_days=days)

    assert refused.value.status_code == 422
    assert not db.method_calls
