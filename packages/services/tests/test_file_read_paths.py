"""FileService read paths: soft-deleted files, fixed error messages and signed links.

The database is a real SQLite session, storage is an in-memory stand-in, and the signature is
checked by an independent copy of the verifier that Core's download route applies, so the
services signer is proved against the format Core accepts.
"""

import base64
import hashlib
import hmac
from datetime import datetime
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import HTTPException
from projectdavid_orm import File, FileStorage, User
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from projectdavid_services.services.file_service import (
    MAX_SIGNED_URL_LIFETIME_SECONDS,
    FileService,
)

SECRET = "unit-test-signing-secret"
BASE_URL = "https://files.example.test"
CONTENT = b"hello world!"
INTERNAL_TEXT = "smb://10.20.30.40/share login svc-files@CORP failed"


def add_file(db, file_id, *, owner="owner", deleted_at=None):
    db.add(
        File(
            id=file_id,
            object="file",
            bytes=len(CONTENT),
            created_at=datetime.now(),
            filename="notes.txt",
            purpose="assistants",
            user_id=owner,
            mime_type="text/plain",
            deleted_at=deleted_at,
        )
    )
    db.add(
        FileStorage(
            file_id=file_id,
            storage_system="samba",
            storage_path=f"{file_id}_notes.txt",
            is_primary=True,
        )
    )


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setenv("SIGNED_URL_SECRET", SECRET)
    monkeypatch.setenv("DOWNLOAD_BASE_URL", BASE_URL)
    engine = create_engine("sqlite:///:memory:")
    for model in (User, File, FileStorage):
        model.__table__.create(engine)
    with Session(engine) as db:
        db.add_all([User(id="owner"), User(id="stranger")])
        add_file(db, "file_live")
        add_file(db, "file_gone", deleted_at=1_700_000_000)
        db.commit()
        files = FileService.__new__(FileService)
        files.db = db
        files.identifier_service = Mock()
        files.samba_client = Mock()
        files.samba_client.download_file_to_bytes.return_value = CONTENT
        yield files
    engine.dispose()


# --- soft-deleted files ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "read",
    [
        lambda files, file_id, user: files.get_file_as_object(file_id, user_id=user),
        lambda files, file_id, user: files.get_file_as_base64(file_id, user_id=user),
        lambda files, file_id, user: files.get_file_with_metadata(
            file_id, user_id=user
        ),
        lambda files, file_id, user: files.get_file_as_signed_url(
            file_id, user_id=user
        ),
    ],
    ids=["object", "base64", "with_metadata", "signed_url"],
)
def test_a_soft_deleted_file_is_not_found_by_every_content_read(service, read):
    assert read(service, "file_live", "owner") is not None
    for user in ("owner", "stranger"):  # the owner and a stranger get the same answer
        with pytest.raises(HTTPException) as error:
            read(service, "file_gone", user)
        assert error.value.status_code == 404


def test_a_soft_deleted_file_has_no_metadata_and_no_trusted_content(service):
    assert service.get_file_by_id("file_live", user_id="owner")["id"] == "file_live"
    assert service.get_file_by_id("file_gone", user_id="owner") is None
    assert service.get_file_by_id("file_gone", user_id="stranger") is None
    assert service.get_file_as_base64_internal(
        "file_live", user_id="owner"
    ) == base64.b64encode(CONTENT).decode("ascii")
    assert service.get_file_as_base64_internal("file_live", user_id="stranger") is None
    assert service.get_file_as_base64_internal("file_live", user_id="") is None
    assert service.get_file_as_base64_internal("file_live", user_id="   ") is None
    assert service.get_file_as_base64_internal("file_gone", user_id="owner") is None
    assert service.get_file_as_base64_internal("file_gone", user_id="stranger") is None


def test_soft_deleting_stays_owner_only_and_happens_once(service):
    # A stranger is told what is told for a file that does not exist, and nothing changes.
    assert service.soft_delete_file_by_id("file_live", user_id="stranger") is False
    assert service.soft_delete_file_by_id("file_missing", user_id="stranger") is False
    assert service.soft_delete_file_by_id("file_gone", user_id="owner") is False
    assert service.soft_delete_file_by_id("file_live", user_id="owner") is True
    assert service.get_file_by_id("file_live", user_id="owner") is None


def test_hard_deletion_still_reaches_a_soft_deleted_file(service):
    # Purging the bytes of a file the owner already deleted must stay possible.
    assert service.delete_file_by_id("file_gone", user_id="owner") is True
    assert service.db.get(File, "file_gone") is None
    service.samba_client.delete_file.assert_called_once_with("file_gone_notes.txt")


# --- fixed error messages -------------------------------------------------------------------


@pytest.mark.parametrize(
    "read",
    [
        lambda files: files.get_file_as_object("file_live", user_id="owner"),
        lambda files: files.get_file_as_base64("file_live", user_id="owner"),
    ],
    ids=["object", "base64"],
)
def test_a_storage_failure_reaches_the_client_as_a_fixed_message(service, read):
    service.samba_client.download_file_to_bytes.side_effect = ConnectionError(
        INTERNAL_TEXT
    )
    with pytest.raises(HTTPException) as error:
        read(service)
    assert error.value.status_code == 500
    assert error.value.detail == "Failed to retrieve file."
    assert isinstance(error.value.__cause__, ConnectionError)  # kept for the server log


@pytest.mark.parametrize(
    "read, message",
    [
        (
            lambda files: files.get_file_by_id("file_live", user_id="owner"),
            "Failed to retrieve file.",
        ),
        (
            lambda files: files.delete_file_by_id("file_live", user_id="owner"),
            "Failed to delete file.",
        ),
        (
            lambda files: files.soft_delete_file_by_id("file_live", user_id="owner"),
            "Failed to soft-delete file.",
        ),
    ],
    ids=["metadata", "delete", "soft_delete"],
)
def test_a_database_failure_reaches_the_client_as_a_fixed_message(
    service, monkeypatch, read, message
):
    def broken(*args, **kwargs):
        raise RuntimeError(INTERNAL_TEXT)

    monkeypatch.setattr(service.db, "query", broken)
    with pytest.raises(HTTPException) as error:
        read(service)
    assert error.value.status_code == 500
    assert error.value.detail == message


# --- signed links ---------------------------------------------------------------------------


def mint(files, file_id="file_live", user="owner", **options):
    return files.get_file_as_signed_url(file_id, user_id=user, **options)


def parameters(link):
    """Split a link into its query values and check its signature as Core's route does."""
    parts = urlparse(link.strip("<>"))
    query = {key: values[0] for key, values in parse_qs(parts.query).items()}
    real_name = query["use_real_filename"] == "True"
    payload = f"{query['file_id']}:{query['expires']}:{str(real_name).lower()}"
    expected = hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    assert hmac.compare_digest(expected, query["signature"])
    return parts, query


@pytest.mark.parametrize("real_name", [False, True])
def test_the_signer_speaks_cores_format(service, real_name):
    parts, query = parameters(mint(service, use_real_filename=real_name))
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == (
        f"{BASE_URL}/v1/files/download"
    )
    assert query["file_id"] == "file_live"
    assert query["use_real_filename"] == str(real_name)
    lifetime = int(query["expires"]) - datetime.utcnow().timestamp()
    assert 3595 <= lifetime <= 3600  # the default lifetime, one hour


@pytest.mark.parametrize(
    "configured",
    [BASE_URL, f"{BASE_URL}/", f"{BASE_URL}/v1/files/download"],
    ids=["origin", "trailing_slash", "full_path"],
)
def test_the_download_path_appears_once_whatever_the_base_url_looks_like(
    service, monkeypatch, configured
):
    monkeypatch.setenv("DOWNLOAD_BASE_URL", configured)
    link = mint(service).strip("<>")
    assert link.startswith(f"{BASE_URL}/v1/files/download?file_id=file_live&")
    assert link.count("/v1/files/download") == 1


def test_a_label_wraps_the_link_for_markdown(service):
    plain = mint(service)
    assert plain.startswith(f"<{BASE_URL}/") and plain.endswith(">")
    labelled = mint(service, label="notes")
    assert labelled.startswith(f"[notes](<{BASE_URL}/") and labelled.endswith(">)")
    parameters(labelled[len("[notes](") : -1])  # the link inside is signed correctly


@pytest.mark.parametrize(
    "variable, value",
    [
        ("SIGNED_URL_SECRET", None),
        ("SIGNED_URL_SECRET", ""),
        ("DOWNLOAD_BASE_URL", None),
        ("DOWNLOAD_BASE_URL", ""),
    ],
    ids=["no_secret", "empty_secret", "no_base_url", "empty_base_url"],
)
def test_the_signer_refuses_when_it_is_not_configured(
    service, monkeypatch, variable, value
):
    if value is None:
        monkeypatch.delenv(variable)
    else:
        monkeypatch.setenv(variable, value)
    with pytest.raises(HTTPException) as error:
        mint(service)
    assert error.value.status_code == 500
    assert error.value.detail == "SIGNED_URL_SECRET or DOWNLOAD_BASE_URL not configured"


@pytest.mark.parametrize(
    "expires_in", [10**9, MAX_SIGNED_URL_LIFETIME_SECONDS + 1, 0, -5]
)
def test_the_signer_refuses_a_lifetime_outside_the_bound(service, expires_in):
    with pytest.raises(HTTPException) as error:
        mint(service, expires_in=expires_in)
    assert error.value.status_code == 422


@pytest.mark.parametrize("expires_in", [1, MAX_SIGNED_URL_LIFETIME_SECONDS])
def test_the_signer_honours_the_ends_of_the_bound(service, expires_in):
    _, query = parameters(mint(service, expires_in=expires_in))
    lifetime = int(query["expires"]) - datetime.utcnow().timestamp()
    assert expires_in - 5 <= lifetime <= expires_in


def test_a_link_is_minted_only_by_the_owner_of_a_live_file(service):
    with pytest.raises(HTTPException) as stranger:
        mint(service, user="stranger")
    with pytest.raises(HTTPException) as missing:
        mint(service, file_id="file_missing")
    # Another tenant's file reads as a missing one: the same status, in the same words.
    assert stranger.value.status_code == missing.value.status_code == 404
    assert stranger.value.detail.replace(
        "file_live", "<id>"
    ) == missing.value.detail.replace("file_missing", "<id>")
