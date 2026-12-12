"""A soft-deleted file stays gone, and a signed link lives for at most a day (INV-KNW-02, PI-10).

These run against a real SQLite session holding the user and file tables, so they prove what
the queries select, not what a stub was asked to return. Storage is replaced by a stand-in.
"""

import importlib
import io
import secrets
from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import HTTPException
from sqlalchemy.engine import create_engine
from sqlalchemy.orm import Session

from src.api.entities_api.models.models import Base, File, User

# The routers package re-exports each router under its module's name.
files_router = importlib.import_module("src.api.entities_api.routers.files_router")

OWNER = SimpleNamespace(user_id="user_owner", is_protected=False)
STRANGER = SimpleNamespace(user_id="user_stranger", is_protected=False)
ONE_DAY = 86_400


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("SIGNED_URL_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DOWNLOAD_BASE_URL", "https://files.example.test")
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine, tables=[User.__table__, File.__table__])
    with Session(engine) as session:
        for name in ("owner", "stranger"):
            session.add(
                User(id=f"user_{name}", email=f"{name}@example.com", full_name=name)
            )
        for file_id, deleted_at in (("file_live", None), ("file_gone", 1_700_000_000)):
            session.add(
                File(
                    id=file_id,
                    object="file",
                    bytes=5,
                    created_at=datetime.now(),
                    filename="notes.txt",
                    purpose="assistants",
                    user_id=OWNER.user_id,
                    mime_type="text/plain",
                    deleted_at=deleted_at,
                )
            )
        session.commit()
        yield session
    engine.dispose()


@pytest.fixture
def storage(monkeypatch):
    """The download route with storage and the erasure check replaced."""
    service = MagicMock()
    service.return_value.get_file_with_metadata.return_value = (
        io.BytesIO(b"hello"),
        "notes.txt",
        "text/plain",
    )
    monkeypatch.setattr(files_router, "FileService", service)
    monkeypatch.setattr(files_router, "erasure_state", lambda *args: None)
    monkeypatch.setattr(files_router, "SessionLocal", lambda: nullcontext())
    return service


def signed(file_id, expires_in=600):
    """The query values of a genuine link for ``file_id``, as the download route takes them."""
    url = files_router._build_signed_url(file_id, expires_in, False)
    query = parse_qs(urlparse(url).query)
    return {
        "file_id": file_id,
        "expires": int(query["expires"][0]),
        "signature": query["signature"][0],
        "use_real_filename": False,
    }


def mint(db, file_id, *, auth_key=OWNER, **query):
    return files_router.generate_signed_url(
        file_id,
        expires_in=query.get("expires_in", 600),
        use_real_filename=False,
        db=db,
        auth_key=auth_key,
    )


def status_of(call, *args, **kwargs):
    with pytest.raises(HTTPException) as error:
        call(*args, **kwargs)
    return error.value.status_code


# --- a soft-deleted file ----------------------------------------------------------------------


def test_a_genuine_link_streams_a_live_file(db, storage):
    response = files_router.download_file(db=db, **signed("file_live"))
    assert response.media_type == "text/plain"
    storage.return_value.get_file_with_metadata.assert_called_once_with(
        "file_live", user_id=OWNER.user_id
    )


def test_a_genuine_link_to_a_soft_deleted_file_answers_not_found(db, storage):
    assert status_of(files_router.download_file, db=db, **signed("file_gone")) == 404
    storage.assert_not_called()  # storage is never opened for a deleted file


def test_a_link_minted_before_the_deletion_stops_working_with_it(db, storage):
    link = signed("file_live")
    assert files_router.download_file(db=db, **link).media_type == "text/plain"

    db.get(File, "file_live").deleted_at = 1_700_000_001
    db.commit()
    assert status_of(files_router.download_file, db=db, **link) == 404


def test_no_new_link_is_minted_for_a_soft_deleted_file(db):
    assert status_of(mint, db, "file_gone") == 404
    assert status_of(mint, db, "file_missing") == 404


# --- the lifetime of a link -------------------------------------------------------------------


@pytest.mark.parametrize("expires_in", [10**9, ONE_DAY + 1, 0, -5])
def test_a_lifetime_outside_the_bound_is_refused(db, expires_in):
    assert status_of(mint, db, "file_live", expires_in=expires_in) == 422


@pytest.mark.parametrize("expires_in", [1, 600, ONE_DAY])
def test_a_lifetime_inside_the_bound_is_honoured(db, expires_in):
    url = mint(db, "file_live", expires_in=expires_in)["signed_url"]
    expires = int(parse_qs(urlparse(url).query)["expires"][0])
    lifetime = expires - datetime.utcnow().timestamp()
    assert expires_in - 5 <= lifetime <= expires_in


def test_the_bound_is_one_day_and_the_refusal_names_it(db):
    assert files_router.MAX_SIGNED_URL_LIFETIME_SECONDS == ONE_DAY
    with pytest.raises(HTTPException) as error:
        mint(db, "file_live", expires_in=ONE_DAY + 1)
    assert error.value.detail == "expires_in must be between 1 and 86400 seconds"


def test_only_the_owner_mints_a_link(db):
    # Another tenant's file answers exactly like a missing one: 404, in the same words.
    answers = []
    for file_id in ("file_live", "file_missing"):
        with pytest.raises(HTTPException) as refused:
            mint(db, file_id, auth_key=STRANGER)
        answers.append((refused.value.status_code, refused.value.detail))
    assert answers == [(404, "File not found")] * 2
    assert mint(db, "file_live")["signed_url"].startswith(
        "https://files.example.test/v1/files/download?"
    )


def test_minting_still_fails_closed_without_the_secret(db, monkeypatch):
    monkeypatch.delenv("SIGNED_URL_SECRET")
    assert status_of(mint, db, "file_live") == 500
