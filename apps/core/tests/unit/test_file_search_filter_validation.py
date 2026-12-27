"""Tests for file_search tool definition and Qdrant Filter validation."""

import pytest
from pydantic import ValidationError
from qdrant_client import models as qdrant_models

from src.api.entities_api.platform_tools.definitions.file_search.file_search import (
    file_search,
)


def test_file_search_definition_documents_qdrant_filter_syntax():
    desc = file_search["function"]["parameters"]["properties"]["filters"]["description"]
    assert "Qdrant" in desc
    assert "must" in desc
    assert "{'page': {'$lte': 5}}" not in desc


def test_qdrant_filter_accepts_documented_examples():
    qdrant_models.Filter.model_validate(
        {"must": [{"key": "file_name", "match": {"value": "models.py"}}]}
    )
    qdrant_models.Filter.model_validate(
        {"must": [{"key": "chunk_index", "range": {"gte": 0, "lte": 20}}]}
    )


def test_qdrant_filter_rejects_legacy_mongo_operators():
    with pytest.raises(ValidationError):
        qdrant_models.Filter.model_validate(
            {"file_name": "models.py", "chunk_index": {"$lte": 20}}
        )
