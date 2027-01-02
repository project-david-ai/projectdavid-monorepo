"""Knowledge context: File, FileStorage, VectorStore, ingestion and signed downloads.

Samba is replaced by an in-memory stand-in and the signing secret is generated at run time.
"""

from __future__ import annotations

import asyncio
import functools
import importlib
import inspect
import io
import itertools
import re
import secrets
import stat
import sys
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs, unquote, urlparse

import pytest
import yaml
from fastapi import HTTPException
from projectdavid_orm.enums import StatusEnum
from projectdavid_orm.projectdavid_orm.models import (
    FileStorage,
    VectorStore,
    VectorStoreFile,
)
from src.api.entities_api.routers.files_router import (
    _build_signed_url,
    _verify_sig,
    download_file,
    generate_signed_url,
    upload_file_endpoint,
)
from src.api.entities_api.services.ingestion.association_reconciliation import (
    lock_active_store,
)
from src.api.entities_api.services.ingestion.embeddings import (
    MODEL_IDENTITY,
    VECTOR_SIZE,
)
from src.api.entities_api.services.ingestion.lifecycle import (
    MAX_SOURCE_BYTES,
    IngestionConflict,
    IngestionLifecycle,
)
from src.api.entities_api.services.ingestion.source_deletion import soft_delete_source
from src.api.entities_api.services.ingestion.visibility import query_visible_store

from invariant_support import answer, app_routes, gap, http_status, outcome, principal

CONTENT = b"hello world!"
MAX_LIFETIME = 86_400  # PI-10: no download link outlives one day


class _FakeSamba:
    """In-memory Samba: the suite never opens a network connection."""

    def __init__(self, *args, **kwargs):
        pass

    def download_file_to_bytes(self, path):
        return CONTENT


@pytest.fixture
def files(monkeypatch, db):
    module = importlib.import_module("projectdavid_services.services.file_service")
    monkeypatch.setattr(module, "SambaClient", _FakeSamba)
    return module.FileService(db)


@pytest.fixture
def signing(monkeypatch):
    monkeypatch.setenv("SIGNED_URL_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("DOWNLOAD_BASE_URL", "https://files.invalid")


def _stored_file(db, make, owner, system="samba", **overrides):
    row = make.file(owner)
    for key, value in overrides.items():
        setattr(row, key, value)
    db.add(
        FileStorage(
            file_id=row.id,
            storage_system=system,
            storage_path=f"{row.id}_notes.txt",
            is_primary=True,
        )
    )
    db.commit()
    return row


def _mint(db, owner, file_id, **query):
    status, body = outcome(
        generate_signed_url,
        file_id,
        expires_in=query.get("expires_in", 600),
        use_real_filename=query.get("use_real_filename", False),
        as_attachment=query.get("as_attachment", False),
        db=db,
        auth_key=principal(owner.id),
    )
    return status, body


def _params(url):
    query = parse_qs(urlparse(url).query)
    params = {
        "file_id": query["file_id"][0],
        "expires": int(query["expires"][0]),
        "signature": query["signature"][0],
        "use_real_filename": query["use_real_filename"][0] == "True",
    }
    if "as_attachment" in query:
        params["as_attachment"] = query["as_attachment"]
    return params


def _download(db, **params):
    return outcome(download_file, db=db, **params)


# --- File aggregate -------------------------------------------------------------------------


@pytest.mark.invariant("INV-KNW-01")
def test_file_metadata_and_content_are_readable_only_by_the_owner(db, make, files):
    owner, stranger = make.user(), make.user()
    stored = _stored_file(db, make, owner)

    # Another tenant's file answers as a missing one does (GAP-10).
    assert files.get_file_by_id(stored.id, user_id=stranger.id) is None
    assert http_status(files.get_file_as_base64, stored.id, user_id=stranger.id) == 404
    assert http_status(files.get_file_as_object, stored.id, user_id=stranger.id) == 404
    assert files.get_file_by_id("file_missing", user_id=owner.id) is None
    assert (
        http_status(files.get_file_as_base64, "file_missing", user_id=owner.id) == 404
    )

    assert files.get_file_by_id(stored.id, user_id=owner.id)["id"] == stored.id
    assert files.get_file_as_object(stored.id, user_id=owner.id).read() == CONTENT


@pytest.mark.invariant("INV-KNW-01", "INV-KNW-02", "INV-IAM-08")
def test_a_foreign_file_answers_exactly_like_a_missing_one(db, make, files, signing):
    owner, stranger = make.user(), make.user()
    stored = _stored_file(db, make, owner)

    calls = {
        "metadata": lambda target, user: files.get_file_by_id(target, user_id=user.id),
        "base64": lambda target, user: files.get_file_as_base64(
            target, user_id=user.id
        ),
        "content stream": lambda target, user: files.get_file_as_object(
            target, user_id=user.id
        ),
        "content with its metadata": lambda target, user: files.get_file_with_metadata(
            target, user_id=user.id
        ),
        "link from the services signer": lambda target, user: (
            files.get_file_as_signed_url(target, user_id=user.id)
        ),
        "link from Core's signing route": lambda target, user: generate_signed_url(
            target,
            expires_in=600,
            use_real_filename=False,
            db=db,
            auth_key=principal(user.id),
        ),
        "soft deletion": lambda target, user: files.soft_delete_file_by_id(
            target, user_id=user.id
        ),
    }
    for name, call in calls.items():
        # A stranger is told exactly what a missing file is told: the same refusal in the same
        # words, or the same "not found" return the route turns into a 404 (GAP-10).
        asked = ("file_missing", stored.id)
        missing = answer(call, "file_missing", stranger, asked=asked)
        assert missing[0] == 404 or missing[1] in (None, False), name
        assert answer(call, stored.id, stranger, asked=asked) == missing, name

    # Nothing the stranger asked for changed or exposed anything: the owner still has the file.
    db.expire_all()
    assert files.get_file_by_id(stored.id, user_id=owner.id)["id"] == stored.id
    assert files.get_file_as_object(stored.id, user_id=owner.id).read() == CONTENT
    assert _mint(db, owner, stored.id)[0] is None


@pytest.mark.invariant("INV-KNW-02")
def test_soft_deletion_is_owner_only_and_stops_new_download_links(
    db, make, files, signing
):
    owner, stranger = make.user(), make.user()
    stored = _stored_file(db, make, owner)
    assert _mint(db, owner, stored.id)[0] is None

    assert soft_delete_source(db, stranger.id, stored.id) is False
    assert soft_delete_source(db, owner.id, stored.id) is True
    db.commit()
    assert soft_delete_source(db, owner.id, stored.id) is False  # once
    assert _mint(db, owner, stored.id)[0] == 404


def _is_not_found(call, *args, user, **kwargs):
    return http_status(call, *args, user_id=user.id, **kwargs) == 404


@pytest.mark.invariant("INV-KNW-02")
def test_a_soft_deleted_file_is_unreadable_on_every_path(db, make, files, signing):
    owner, stranger = make.user(), make.user()
    stored = _stored_file(db, make, owner)
    _, minted = _mint(db, owner, stored.id)
    soft_delete_source(db, owner.id, stored.id)
    db.commit()

    leaks = []
    # The owner and a stranger get the same answer: a 403 for the stranger would confirm that
    # the deleted file ever existed.
    for role, asker in (("owner", owner), ("stranger", stranger)):
        if outcome(files.get_file_by_id, stored.id, user_id=asker.id) != (None, None):
            leaks.append(f"GET /v1/files/{{id}} ({role})")
        if not _is_not_found(files.get_file_as_base64, stored.id, user=asker):
            leaks.append(f"GET /v1/files/{{id}}/base64 ({role})")
        if not _is_not_found(files.get_file_as_object, stored.id, user=asker):
            leaks.append(f"file content as a stream ({role})")
        if not _is_not_found(files.get_file_with_metadata, stored.id, user=asker):
            leaks.append(f"content with its metadata ({role})")
        if not _is_not_found(files.get_file_as_signed_url, stored.id, user=asker):
            leaks.append(f"a new link from the services signer ({role})")
        if _mint(db, asker, stored.id)[0] != 404:
            leaks.append(f"a new link from Core's signing route ({role})")
    if files.get_file_as_base64_internal(stored.id, user_id=owner.id) is not None:
        leaks.append("attachment hydration (internal path, owner)")
    if files.get_file_as_base64_internal(stored.id, user_id=stranger.id) is not None:
        leaks.append("attachment hydration (internal path, stranger)")
    if _download(db, **_params(minted["signed_url"]))[0] != 404:
        leaks.append("signed download minted before the deletion")
    assert not leaks, f"soft-deleted file still served by: {', '.join(leaks)}"


@pytest.mark.invariant("INV-KNW-02")
def test_a_signed_download_never_opens_storage_for_a_soft_deleted_file(
    db, make, monkeypatch, signing
):
    # Core checks the deletion itself, so a services release that predates the check cannot
    # reopen it: the file service is replaced by one that fails the test when it is used.
    owner = make.user()
    stored = _stored_file(db, make, owner)
    _, minted = _mint(db, owner, stored.id)
    soft_delete_source(db, owner.id, stored.id)
    db.commit()

    def storage_is_opened(*args, **kwargs):
        raise AssertionError("storage was opened for a soft-deleted file")

    router = importlib.import_module("src.api.entities_api.routers.files_router")
    monkeypatch.setattr(router, "FileService", storage_is_opened)
    assert _download(db, **_params(minted["signed_url"]))[0] == 404


# --- Process: signed download ---------------------------------------------------------------


@pytest.mark.invariant("PI-10")
def test_a_signed_link_is_minted_only_by_the_owner_and_cannot_be_altered(
    db, make, files, signing
):
    owner, stranger = make.user(), make.user()
    stored = _stored_file(db, make, owner)
    other = _stored_file(db, make, owner)

    assert (
        _mint(db, stranger, stored.id)[0] == 404
    )  # another tenant's file, as a missing one
    assert _mint(db, owner, "file_missing")[0] == 404
    status, minted = _mint(db, owner, stored.id)
    params = _params(minted["signed_url"])
    assert minted["signed_url"].startswith("https://files.invalid/v1/files/download?")

    assert _download(db, **params)[0] is None  # the genuine link streams
    assert _download(db, **{**params, "file_id": other.id})[0] == 403
    assert _download(db, **{**params, "expires": params["expires"] + 3600})[0] == 403
    assert _download(db, **{**params, "use_real_filename": True})[0] == 403
    assert _download(db, **{**params, "signature": "0" * 64})[0] == 403

    expired = _params(_build_signed_url(stored.id, -5, False))
    assert _download(db, **expired)[0] == 400


@pytest.mark.invariant("PI-10")
def test_signing_fails_closed_without_a_configured_secret(
    db, make, monkeypatch, files, signing
):
    owner = make.user()
    stored = _stored_file(db, make, owner)
    _, minted = _mint(db, owner, stored.id)
    params = _params(minted["signed_url"])

    monkeypatch.delenv("SIGNED_URL_SECRET")
    assert _mint(db, owner, stored.id)[0] == 500
    assert (
        _verify_sig(params["file_id"], params["expires"], params["signature"], False)
        is False
    )
    assert _download(db, **params)[0] == 403


@pytest.mark.invariant("PI-10")
def test_a_signed_link_has_a_bounded_lifetime(db, make, files, signing):
    owner = make.user()
    stored = _stored_file(db, make, owner)
    mint_with_services = functools.partial(
        files.get_file_as_signed_url, stored.id, user_id=owner.id
    )

    # Both signers refuse a lifetime outside 1..86,400 seconds, whatever the caller asks.
    for lifetime in (10**9, MAX_LIFETIME + 1, 0, -5):
        assert _mint(db, owner, stored.id, expires_in=lifetime)[0] == 422, lifetime
        assert http_status(mint_with_services, expires_in=lifetime) == 422, lifetime

    # The longest allowed lifetime is still honoured, and no link outlives it.
    status, minted = _mint(db, owner, stored.id, expires_in=MAX_LIFETIME)
    assert status is None
    lifetime = _params(minted["signed_url"])["expires"] - datetime.utcnow().timestamp()
    assert 0 < lifetime <= MAX_LIFETIME + 5, f"link valid for {lifetime:.0f} seconds"
    assert http_status(mint_with_services, expires_in=MAX_LIFETIME) is None


@pytest.mark.invariant("PI-10")
def test_every_link_signer_fails_closed_and_speaks_cores_format(
    db, make, monkeypatch, files, signing
):
    owner = make.user()
    stored = _stored_file(db, make, owner)
    mint = functools.partial(files.get_file_as_signed_url, stored.id, user_id=owner.id)

    # No secret (unset or empty) or no base URL: the services signer refuses. There is no
    # fallback key that anyone could guess.
    monkeypatch.delenv("SIGNED_URL_SECRET")
    assert http_status(mint) == 500
    monkeypatch.setenv("SIGNED_URL_SECRET", "")
    assert http_status(mint) == 500
    monkeypatch.setenv("SIGNED_URL_SECRET", secrets.token_hex(32))
    monkeypatch.delenv("DOWNLOAD_BASE_URL")
    assert http_status(mint) == 500
    monkeypatch.setenv("DOWNLOAD_BASE_URL", "https://files.invalid")

    # Configured, it speaks Core's format: Core verifies the signature, and Core's download
    # route streams the file, with or without the filename flag in the signed payload.
    for real_name in (False, True):
        url = mint(use_real_filename=real_name).strip("<>")
        assert url.startswith("https://files.invalid/v1/files/download?")
        params = _params(url)
        assert params["use_real_filename"] is real_name
        assert _verify_sig(
            params["file_id"], params["expires"], params["signature"], real_name
        )
        assert _download(db, **params)[0] is None


# --- VectorStore aggregate and ingestion --------------------------------------------------------


def _store(db, owner, **overrides):
    values = dict(
        id=f"vs_{secrets.token_hex(6)}",
        name="docs",
        user_id=owner.id,
        collection_name=f"col_{secrets.token_hex(6)}",
        vector_size=VECTOR_SIZE,
        embedding_model=MODEL_IDENTITY,
        distance_metric="Cosine",
        status=StatusEnum.active,
        file_count=0,
    )
    values.update(overrides)
    row = VectorStore(**values)
    db.add(row)
    db.commit()
    return row


@pytest.mark.invariant("INV-KNW-03")
def test_a_vector_store_is_usable_only_by_its_owner_while_active(db, make):
    owner, stranger = make.user(), make.user()
    live = _store(db, owner)
    deleted = _store(db, owner, deleted_at=int(time.time()))
    retired = _store(db, owner, status=StatusEnum.deleted)

    assert lock_active_store(db, owner.id, live.id).id == live.id
    for store_id, user in (
        (live.id, stranger),
        (deleted.id, owner),
        (retired.id, owner),
    ):
        with pytest.raises(IngestionConflict):
            lock_active_store(db, user.id, store_id)
    with pytest.raises(IngestionConflict):
        lock_active_store(db, owner.id, "vs_missing")
    make.receipt(owner, "pending")
    with pytest.raises(HTTPException) as quarantined:
        lock_active_store(db, owner.id, live.id)
    assert quarantined.value.status_code == 409


class _RecordingManager:
    def __init__(self):
        self.calls = []

    def query_store(self, **kwargs):
        self.calls.append(kwargs)
        return []


def _association(db, store, source, *, status, generation=None, chunks=None):
    row = VectorStoreFile(
        id=f"vsf_{secrets.token_hex(6)}",
        vector_store_id=store.id,
        source_file_id=source.id,
        file_name=source.filename,
        file_path=source.id,
        status=status,
        attempt_count=1,
        ingestion_generation=generation,
        indexed_chunk_count=chunks,
    )
    db.add(row)
    db.commit()
    return row


@pytest.mark.invariant("INV-KNW-04")
def test_search_sees_only_published_generations_of_live_owned_sources(
    db, make, session_factory
):
    owner, stranger = make.user(), make.user()
    store = _store(db, owner)
    published = _association(
        db,
        store,
        make.file(owner),
        status=StatusEnum.completed,
        generation="g-live",
        chunks=3,
    )
    # Still processing: invisible even though its chunks are already counted.
    _association(
        db,
        store,
        make.file(owner),
        status=StatusEnum.processing,
        generation="g-busy",
        chunks=3,
    )
    _association(
        db,
        store,
        make.file(owner, deleted=True),
        status=StatusEnum.completed,
        generation="g-del",
        chunks=2,
    )
    expired_source = make.file(owner)
    expired_source.expires_at = datetime.utcnow() - timedelta(seconds=1)
    db.commit()
    _association(
        db,
        store,
        expired_source,
        status=StatusEnum.completed,
        generation="g-exp",
        chunks=2,
    )
    _association(
        db,
        store,
        make.file(owner),
        status=StatusEnum.completed,
        generation="g-empty",
        chunks=0,
    )

    manager = _RecordingManager()
    caller = {"should": [{"key": "file_id", "match": {"value": "anything"}}]}
    query_visible_store(
        manager,
        owner_id=owner.id,
        store_id=store.id,
        query_vector=[0.0] * 4,
        filters=caller,
        session_factory=session_factory,
    )
    (call,) = manager.calls
    assert call["store_name"] == store.collection_name
    boundary, nested_caller = call["filters"]["must"]
    assert nested_caller == caller  # the caller's filter is ANDed, never a replacement
    generations = [
        condition["match"]["value"]
        for alternative in boundary["should"]
        for condition in alternative.get("must", [])
        if condition.get("key") == "ingestion_generation"
    ]
    assert generations == ["g-live"]
    assert published.id in str(boundary)

    with pytest.raises(IngestionConflict):  # someone else's store
        query_visible_store(
            manager,
            owner_id=stranger.id,
            store_id=store.id,
            query_vector=[0.0] * 4,
            session_factory=session_factory,
        )


@pytest.fixture
def clock():
    return {"now": 1_800_000_000}


@pytest.fixture
def lifecycle(session_factory, clock):
    return IngestionLifecycle(
        session_factory=session_factory,
        clock=lambda: clock["now"],
        lease_seconds=300,
        max_attempts=2,
    )


@pytest.mark.invariant("INV-KNW-05")
def test_only_live_owned_sources_enter_a_managed_store_and_admission_is_idempotent(
    db, make, lifecycle
):
    owner, stranger = make.user(), make.user()
    store = _store(db, owner)
    foreign_model = _store(db, owner, embedding_model="other-model@1")
    source = make.file(owner)
    oversized = make.file(owner)
    oversized.bytes = MAX_SOURCE_BYTES + 1
    empty = make.file(owner)
    empty.bytes = 0
    db.commit()

    for user, store_id, file_id in (
        (owner, store.id, make.file(stranger).id),  # someone else's file
        (owner, store.id, make.file(owner, deleted=True).id),
        (owner, store.id, oversized.id),
        (owner, store.id, empty.id),
        (owner, foreign_model.id, source.id),  # not the pinned embedding contract
        (stranger, store.id, source.id),
    ):
        with pytest.raises(IngestionConflict):
            lifecycle.admit(user.id, store_id, file_id)

    first = lifecycle.admit(owner.id, store.id, source.id)
    assert lifecycle.admit(owner.id, store.id, source.id) == first
    db.expire_all()
    assert db.get(VectorStore, store.id).file_count == 1
    assert db.query(VectorStoreFile).count() == 1


@pytest.mark.invariant("PI-08")
def test_ingestion_claims_are_fenced_by_generation_and_lease(
    db, make, lifecycle, clock
):
    owner = make.user()
    store = _store(db, owner)
    association = lifecycle.admit(owner.id, store.id, make.file(owner).id)

    first = lifecycle.claim(owner.id, association)
    assert first.generation and first.attempt == 1
    assert lifecycle.claim(owner.id, association) is None  # leased: no second worker
    lifecycle.heartbeat(first)

    clock["now"] += 301  # the lease lapses; a new worker takes over
    second = lifecycle.claim(owner.id, association)
    assert second.generation != first.generation and second.attempt == 2
    with pytest.raises(IngestionConflict):  # the stale worker can no longer publish
        lifecycle.complete(first, 3, lambda claim: 3)
    with pytest.raises(IngestionConflict):  # nor publish an unverified count
        lifecycle.complete(second, 3, lambda claim: 2)
    with pytest.raises(ValueError):
        lifecycle.complete(second, 0, lambda claim: 0)

    lifecycle.complete(second, 3, lambda claim: 3)
    db.expire_all()
    row = db.get(VectorStoreFile, association)
    assert row.status == StatusEnum.completed and row.indexed_chunk_count == 3
    assert (
        row.ingestion_generation == second.generation and row.lease_expires_at is None
    )
    assert lifecycle.claim(owner.id, association) is None


@pytest.mark.invariant("PI-08", "INV-ARC-03")
def test_ingestion_retries_with_backoff_then_fails_with_a_fixed_message(
    db, make, lifecycle, clock
):
    owner = make.user()
    store = _store(db, owner)
    association = lifecycle.admit(owner.id, store.id, make.file(owner).id)

    lifecycle.fail(lifecycle.claim(owner.id, association), retryable=True)
    db.expire_all()
    row = db.get(VectorStoreFile, association)
    assert row.status == StatusEnum.queued and row.next_attempt_at == clock["now"] + 30
    assert lifecycle.claim(owner.id, association) is None  # backing off

    clock["now"] += 30
    lifecycle.fail(
        lifecycle.claim(owner.id, association), retryable=True
    )  # last attempt
    db.expire_all()
    row = db.get(VectorStoreFile, association)
    assert row.status == StatusEnum.failed and row.next_attempt_at is None
    assert row.error_message == "Document ingestion failed."
    clock["now"] += 3600
    assert lifecycle.claim(owner.id, association) is None


class _BrokenSamba(_FakeSamba):
    def download_file_to_bytes(self, path):
        raise ConnectionError("smb://10.20.30.40/share login svc-files@CORP failed")


def _broken_database(*args, **kwargs):
    raise RuntimeError("mysql+pymysql://svc:hunter2@10.20.30.40:3306/prod is down")


@pytest.mark.invariant("INV-ARC-03")
def test_a_storage_failure_reaches_the_client_as_a_fixed_message(db, make, monkeypatch):
    module = importlib.import_module("projectdavid_services.services.file_service")
    monkeypatch.setattr(module, "SambaClient", _BrokenSamba)
    owner = make.user()
    stored = _stored_file(db, make, owner)
    service = module.FileService(db)

    def read(call):
        return functools.partial(call, stored.id, user_id=owner.id)

    broken_storage = {
        "file content as a stream": (read(service.get_file_as_object), "retrieve"),
        "file content as base64": (read(service.get_file_as_base64), "retrieve"),
    }
    broken_database = {
        "file metadata": (read(service.get_file_by_id), "retrieve"),
        "soft deletion": (read(service.soft_delete_file_by_id), "soft-delete"),
    }

    leaks = []
    for failure_of, paths in (
        (None, broken_storage),
        (_broken_database, broken_database),
    ):
        if failure_of is not None:
            monkeypatch.setattr(db, "query", failure_of)
        for path, (call, verb) in paths.items():
            with pytest.raises(HTTPException) as failure:
                call()
            detail = str(failure.value.detail)
            if failure.value.status_code != 500 or detail != f"Failed to {verb} file.":
                leaks.append(f"{path}: {detail}")
    assert not leaks, "HTTP 500 carries internal text: " + "; ".join(leaks)


# --- INV-IAM-17: what erasure leaves of a file on a versioned store (GAP-223, open) --------------


class _VersionedBucket:
    """A versioned S3 bucket as boto3 sees it, for what a deletion leaves behind."""

    class _Missing(Exception):
        response = {"Error": {"Code": "404"}}

    def __init__(self, listing_answer: str = "") -> None:
        self.versions: dict[str, list[tuple[str, bool]]] = {}
        #: The store's error code when its versions are asked for, "" when it lists them.
        self.listing_answer = listing_answer

    def put(self, key: str) -> None:
        self.versions.setdefault(key, []).append(
            (f"v{len(self.versions.get(key, []))}", False)
        )

    def head_object(self, Bucket, Key):
        history = self.versions.get(Key)
        if not history or history[-1][1]:
            raise self._Missing()
        return {"ContentLength": 1, "Metadata": {}}

    def delete_object(self, Bucket, Key):
        history = self.versions.setdefault(Key, [])
        history.append((f"m{len(history)}", True))
        return {}

    def list_object_versions(self, Bucket, Prefix, **_):
        if self.listing_answer:
            error = RuntimeError(self.listing_answer)
            error.response = {"Error": {"Code": self.listing_answer}}
            raise error
        rows = [
            (key, version)
            for key, history in self.versions.items()
            if key.startswith(Prefix)
            for version in history
        ]
        return {
            "Versions": [
                {"Key": k, "VersionId": v} for k, (v, marker) in rows if not marker
            ],
            "DeleteMarkers": [
                {"Key": k, "VersionId": v} for k, (v, marker) in rows if marker
            ],
        }

    def delete_objects(self, Bucket, Delete):
        for target in Delete["Objects"]:
            history = self.versions.get(target["Key"], [])
            self.versions[target["Key"]] = [
                v for v in history if v[0] != target["VersionId"]
            ]
        return {}

    def kept(self) -> list[str]:
        return [
            v
            for history in self.versions.values()
            for v, marker in history
            if not marker
        ]


def _erase_one_file_from_s3(
    db, make, monkeypatch, bucket=None, **settings
) -> _VersionedBucket:
    import projectdavid_services.storage as storage
    from projectdavid_orm import FileStorage
    from projectdavid_services.storage.s3_backend import S3StorageBackend
    from src.api.entities_api.services.user_service import UserService

    monkeypatch.delenv("STORAGE_PURGE_SOCKET", raising=False)
    monkeypatch.delenv("STORAGE_S3_HARD_DELETE_VERSIONS", raising=False)
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    config = storage.load_storage_config(
        {
            "STORAGE_BACKEND": "s3",
            "STORAGE_S3_BUCKET": "bucket",
            "STORAGE_S3_REGION": "eu-west-1",
            **settings,
        }
    )
    bucket = bucket or _VersionedBucket()
    backend = S3StorageBackend(config, client=bucket)
    bucket.put(backend._object_key("objects/file_a.txt")[1])
    owner = make.user()
    file = make.file(owner)
    db.add(
        FileStorage(
            file_id=file.id, storage_system="s3", storage_path="objects/file_a.txt"
        )
    )
    db.commit()
    monkeypatch.setattr(storage, "get_storage_backend", lambda *args, **kwargs: backend)
    UserService()._erase_physical_files(db, owner.id)
    return bucket


@pytest.mark.invariant("INV-IAM-17")
def test_erasure_removes_every_version_where_the_deployment_deletes_versions(
    db, make, monkeypatch
):
    bucket = _erase_one_file_from_s3(
        db, make, monkeypatch, STORAGE_S3_HARD_DELETE_VERSIONS="true"
    )
    assert bucket.kept() == []


@pytest.mark.invariant("INV-IAM-17")
def test_erasure_leaves_no_version_with_the_default_settings(db, make, monkeypatch):
    bucket = _erase_one_file_from_s3(db, make, monkeypatch)
    assert bucket.kept() == []


@pytest.mark.invariant("INV-IAM-17")
def test_erasure_keeps_versions_where_the_operator_says_so(db, make, monkeypatch):
    bucket = _erase_one_file_from_s3(
        db, make, monkeypatch, STORAGE_S3_HARD_DELETE_VERSIONS="false"
    )
    assert bucket.kept() != []


@pytest.mark.invariant("INV-IAM-17")
def test_erasure_deletes_from_a_store_that_has_no_listing_of_versions(
    db, make, monkeypatch
):
    bucket = _VersionedBucket(listing_answer="NotImplemented")
    _erase_one_file_from_s3(db, make, monkeypatch, bucket=bucket)
    assert [history[-1][1] for history in bucket.versions.values()] == [True]


@pytest.mark.invariant("INV-IAM-17")
def test_erasure_is_not_reported_while_the_versions_may_not_be_removed(
    db, make, monkeypatch
):
    bucket = _VersionedBucket(listing_answer="AccessDenied")
    with pytest.raises(HTTPException) as refused:
        _erase_one_file_from_s3(db, make, monkeypatch, bucket=bucket)
    assert refused.value.status_code == 503


@pytest.mark.invariant("INV-IAM-17")
@gap(
    "GAP-223",
    "a file that was deleted for good before the erasure left its versions behind a delete "
    "marker, and no record names them any more",
)
def test_erasure_leaves_no_version_of_a_file_that_was_deleted_before(
    db, make, monkeypatch
):
    bucket = _VersionedBucket()
    bucket.put("objects/earlier.txt")
    bucket.delete_object(Bucket="bucket", Key="objects/earlier.txt")
    _erase_one_file_from_s3(db, make, monkeypatch, bucket=bucket)
    assert bucket.kept() == []


# ------------------------------------------------------ records that erasure waits for (INV-KNW-06)


class _Writer:
    def __init__(self, fail=False):
        self.fail, self.written = fail, []

    def write(self, claim, start, chunks, vectors):
        if self.fail:
            raise ConnectionError("the vector store did not answer")
        self.written.extend(chunks)

    def count(self, claim):
        return len(self.written)


def _ingestion(db, make, session_factory, *, stored=True, downloader=None, writer=None):
    """The real worker over one admitted source, with the real claim, record and drain check."""
    from functools import partial
    from types import SimpleNamespace

    from src.api.entities_api.services.ingestion import execution, worker

    owner = make.user()
    store = _store(db, owner)
    source = make.file(owner)
    source.bytes = 5
    if stored:
        db.add(
            FileStorage(
                file_id=source.id,
                storage_system="samba",
                storage_path="path",
                is_primary=True,
                created_at=datetime.utcnow(),
            )
        )
    db.commit()
    lifecycle = IngestionLifecycle(session_factory=session_factory)
    association = lifecycle.admit(owner.id, store.id, source.id)

    def read(life, claim, destination):
        destination.write_text("hello", encoding="utf-8")

    runtime = SimpleNamespace(
        identity=MODEL_IDENTITY,
        fits=lambda text: True,
        encode=lambda texts: [[1.0] + [0.0] * (VECTOR_SIZE - 1) for _ in texts],
    )
    executor = partial(execution.execute_claim, downloader=downloader or read)
    if not stored:
        executor = execution.execute_claim  # the real read, which finds no storage
    instance = worker.IngestionWorker(
        lifecycle,
        runtime,
        writer or _Writer(),
        None,
        None,
        worker_id="worker-a",
        executor=executor,
    )
    return SimpleNamespace(
        owner=owner,
        store=store,
        source=source,
        association=association,
        worker=instance,
        lifecycle=lifecycle,
        sessions=session_factory,
    )


def _records(session_factory):
    from projectdavid_orm import IngestionActivity

    with session_factory() as db:
        return [(row.user_id, row.worker_id) for row in db.query(IngestionActivity)]


def _drains(session_factory, user_id):
    from src.api.entities_api.services.erasure_state import lock_user
    from src.api.entities_api.services.ingestion.activity import require_ingestion_drain

    with session_factory.begin() as db:
        lock_user(db, user_id)
        require_ingestion_drain(db, user_id)


@pytest.mark.invariant("INV-KNW-06")
@pytest.mark.parametrize(
    "what", ["no storage", "read fails", "detached", "erasure requested"]
)
def test_a_source_read_that_fails_or_is_refused_keeps_no_erasure_waiting(
    db, make, session_factory, what
):
    from src.api.entities_api.services.ingestion.association_reconciliation import (
        detach_association,
    )

    scene = {}

    def read(life, claim, destination):
        destination.write_text("hel", encoding="utf-8")
        if what == "read fails":
            raise OSError("storage outage")
        if what == "detached":
            with session_factory.begin() as session:
                assert detach_association(
                    session,
                    scene["s"].owner.id,
                    scene["s"].store.id,
                    claim.association_id,
                )
        else:
            make.receipt(scene["s"].owner)
        life.heartbeat(claim)  # the fence refuses the read, as download_source does

    scene["s"] = state = _ingestion(
        db, make, session_factory, stored=what != "no storage", downloader=read
    )

    assert state.worker.run_candidate(state.owner.id, state.association)

    assert _records(session_factory) == []
    _drains(session_factory, state.owner.id)


@pytest.mark.invariant("INV-KNW-06")
def test_a_write_that_may_still_land_keeps_its_record(db, make, session_factory):
    state = _ingestion(db, make, session_factory, writer=_Writer(fail=True))

    assert state.worker.run_candidate(state.owner.id, state.association)

    assert _records(session_factory) == [(state.owner.id, "worker-a")]
    with pytest.raises(HTTPException):
        _drains(session_factory, state.owner.id)


@pytest.mark.invariant("INV-KNW-06")
def test_the_records_of_a_process_are_removed_only_on_proof_that_it_is_gone(
    db, make, session_factory
):
    from src.api.entities_api.services.ingestion.activity import (
        recover_activities,
        register_activity,
    )

    owner = make.user()
    for worker_id in ("alive", "gone", "back"):
        register_activity(
            session_factory,
            user_id=owner.id,
            worker_id=worker_id,
            kind="document",
            clock=lambda: 1,  # years old: age is no proof
        )
    answers = {"alive": [False], "gone": [True, True], "back": [True, False]}
    waited = []

    removed = recover_activities(
        session_factory,
        worker_id="me",
        is_free=lambda worker_id: answers[worker_id].pop(0),
        wait=waited.append,
    )

    assert removed == 1
    assert sorted(worker for _, worker in _records(session_factory)) == [
        "alive",
        "back",
    ]
    assert waited and waited[0] >= 10


@pytest.mark.invariant("INV-KNW-06")
def test_a_process_that_does_not_hold_its_lock_records_no_work(
    db, make, session_factory
):
    from types import SimpleNamespace

    state = _ingestion(db, make, session_factory)
    state.worker.lock = SimpleNamespace(held=lambda: False)

    assert not state.worker.run_candidate(state.owner.id, state.association)

    assert _records(session_factory) == []
    assert state.worker.writer.written == []


# ---------------------------------------------------- what one owner stores (INV-KNW-13)


def _upload(db, owner, size, name="notes.txt"):
    from starlette.datastructures import Headers, UploadFile

    sent = UploadFile(
        file=io.BytesIO(b"x" * size),
        filename=name,
        headers=Headers({"content-type": "text/plain"}),
    )
    return outcome(
        upload_file_endpoint,
        purpose="assistants",
        file=sent,
        db=db,
        auth_key=principal(owner.id),
    )


@pytest.fixture
def local_storage(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(tmp_path))


@pytest.mark.invariant("INV-KNW-13")
def test_what_one_owner_stores_is_bounded(db, make, files, local_storage, monkeypatch):
    from unittest.mock import MagicMock

    from src.api.entities_api.routers.files_router import get_file_as_base64

    vectors_router = importlib.import_module(
        "src.api.entities_api.routers.vectors_router"
    )

    owner, other = make.user(), make.user()
    monkeypatch.setenv("FILE_MAX_UPLOAD_BYTES", "10")
    assert _upload(db, owner, 11)[0] == 413
    status, held = _upload(db, owner, 10)
    assert status is None
    monkeypatch.setenv("FILE_MAX_COUNT_PER_OWNER", "1")
    assert _upload(db, owner, 1)[0] == 409
    assert _upload(db, other, 1)[0] is None
    monkeypatch.setenv("FILE_MAX_COUNT_PER_OWNER", "100")
    monkeypatch.setenv("FILE_MAX_BYTES_PER_OWNER", "15")
    assert _upload(db, owner, 6)[0] == 409
    assert _upload(db, owner, 5)[0] is None

    monkeypatch.setenv("FILE_BASE64_MAX_BYTES", "9")
    status, _ = outcome(
        get_file_as_base64, held.id, db=db, auth_key=principal(owner.id)
    )
    assert status == 413
    # Where the operator sets nothing, a document that a client of an earlier release indexes
    # still comes back as base64: up to 100 MiB.
    monkeypatch.delenv("FILE_BASE64_MAX_BYTES")
    files_router = importlib.import_module("src.api.entities_api.routers.files_router")
    assert files_router._max_base64_bytes() == 100 * 1024 * 1024

    runtime = MagicMock()
    monkeypatch.setattr(vectors_router, "get_vector_runtime", lambda: runtime)
    monkeypatch.setenv("VECTOR_STORE_MAX_PER_OWNER", "1")

    def create(name):
        data = vectors_router.StoreCreate(
            shared_id=name, name=name, vector_size=4, distance_metric="COSINE"
        )
        return outcome(
            vectors_router.create_vector_store,
            data,
            owner_id=None,
            db=db,
            auth_key=principal(owner.id),
        )[0]

    assert create("vs_first") is None
    assert create("vs_second") == 409
    assert runtime.create_store.call_count == 1


@pytest.mark.invariant("INV-KNW-13")
def test_a_download_reads_the_object_as_it_sends_it(
    db, make, files, local_storage, signing, monkeypatch
):
    from projectdavid_services.storage.local_backend import LocalStorageBackend

    owner = make.user()
    status, stored = _upload(db, owner, 3_000_000)
    assert status is None

    def whole(self, key):
        raise AssertionError("the object was read whole")

    monkeypatch.setattr(LocalStorageBackend, "get_bytes", whole)
    _, minted = _mint(db, owner, stored.id)
    answered = download_file(db=db, **_params(minted["signed_url"]))

    async def sent():
        return [len(chunk) async for chunk in answered.body_iterator]

    chunks = asyncio.run(sent())
    assert sum(chunks) == 3_000_000 and len(chunks) > 1


# ------------------------------------------------ one document, one owner (INV-KNW-12)


@pytest.mark.invariant("INV-KNW-12")
def test_a_parser_that_never_returns_fails_its_file_and_holds_no_other(
    db, make, session_factory, monkeypatch
):
    from src.api.entities_api.services.ingestion import parse_process

    stuck = _ingestion(db, make, session_factory)
    other = _ingestion(db, make, session_factory)
    real = parse_process._command
    monkeypatch.setenv("INGESTION_PARSE_SECONDS", "2")
    monkeypatch.setattr(
        parse_process,
        "_command",
        lambda *args: [sys.executable, "-c", "import time; time.sleep(20)"],
    )
    started = time.monotonic()
    assert stuck.worker.run_candidate(stuck.owner.id, stuck.association)
    assert time.monotonic() - started < 15
    monkeypatch.setattr(parse_process, "_command", real)
    assert other.worker.run_candidate(other.owner.id, other.association)

    db.expire_all()
    assert db.get(VectorStoreFile, stuck.association).status.value == "failed"
    assert db.get(VectorStoreFile, other.association).status.value == "completed"
    # the child is gone and nothing of the attempt is left for erasure to wait for
    assert _records(session_factory) == []


@pytest.mark.invariant("INV-KNW-12")
def test_a_parser_has_a_bounded_memory(monkeypatch, tmp_path):
    from src.api.entities_api.services.ingestion import parse_process

    monkeypatch.setenv("INGESTION_PARSE_MEMORY_MB", "300")
    hungry = (
        "from src.api.entities_api.services.ingestion import parse_process as p\n"
        "def parse(path, fits):\n"
        "    bytes(500 * 1024 * 1024)\n"
        "    yield p.Chunk('text', {})\n"
        "p.iter_chunks = parse\n"
        "raise SystemExit(p.main(__import__('sys').argv[1:]))\n"
    )
    monkeypatch.setattr(
        parse_process,
        "_command",
        lambda path, out, mb: [
            sys.executable,
            "-c",
            hungry,
            str(path),
            str(out),
            str(mb),
        ],
    )
    source = tmp_path / "document.txt"
    source.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="could not be parsed"):
        list(parse_process.parse_apart(source, lambda text: True))


@pytest.mark.invariant("INV-KNW-12")
def test_ingestion_takes_owners_in_turn(db, make, session_factory, monkeypatch):
    from types import SimpleNamespace

    from src.api.entities_api.services.ingestion import lifecycle as module

    order = itertools.count()
    monkeypatch.setattr(
        module, "uuid4", lambda: SimpleNamespace(hex=f"{next(order):032d}")
    )
    lifecycle = IngestionLifecycle(session_factory=session_factory)
    # the busy owner's id and files come first
    busy, quiet = make.user(user_id="user_a"), make.user(user_id="user_b")
    for owner, files in ((busy, 3), (quiet, 1)):
        store = _store(db, owner)
        for _ in range(files):
            source = make.file(owner)
            source.bytes = 5
            db.commit()
            lifecycle.admit(owner.id, store.id, source.id)

    taken, last = [], ""
    for _ in range(4):
        ((owner_id, association),) = lifecycle.due_candidates(after_id=last, limit=1)
        assert lifecycle.claim(owner_id, association) is not None
        taken.append(owner_id)
        last = association
    assert set(taken[:2]) == {busy.id, quiet.id}, taken
    assert taken.count(quiet.id) == 1


# ------------------------------------------------------------------ purge (INV-KNW-07)


@pytest.mark.invariant("INV-KNW-07")
@pytest.mark.parametrize("daemon", ["soft_deleted", "expired"])
@pytest.mark.parametrize("system", ["local", "samba"])
def test_a_purge_removes_the_bytes_where_they_were_written(
    db, make, monkeypatch, tmp_path, daemon, system
):
    shared, root = tmp_path / "shared", tmp_path / "shared" / "objects"
    root.mkdir(parents=True)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(root))
    module = importlib.import_module(
        f"src.api.entities_api.daemons.purge_{daemon}_files"
    )
    monkeypatch.setattr(module, "SHARED_PATH", str(shared))
    monkeypatch.setattr(module, "DRY_RUN", False)

    owner = make.user()
    source = make.file(owner, deleted=daemon == "soft_deleted")
    if daemon == "soft_deleted":
        source.deleted_at = int(time.time()) - 30 * 86_400
    else:
        source.expires_at = datetime.utcnow() - timedelta(days=30)
    db.add(
        FileStorage(
            file_id=source.id,
            storage_system=system,
            storage_path=f"{owner.id}/notes.txt",
            is_primary=True,
            created_at=datetime.utcnow(),
        )
    )
    db.commit()
    # A legacy samba row is found where the share is mounted, a local one under its own root.
    base = shared if system == "samba" else root
    stored = base / owner.id / "notes.txt"
    stored.parent.mkdir(parents=True)
    stored.write_bytes(CONTENT)
    file_id = source.id
    db.close()

    purge = getattr(module, f"purge_{daemon}")
    with module.SessionLocal() as session:
        attempted, deleted = purge(session)

    assert (attempted, deleted) == (1, 1)
    assert not stored.exists()
    with module.SessionLocal() as session:
        assert session.query(FileStorage).filter_by(file_id=file_id).count() == 0


@pytest.mark.invariant("INV-KNW-03")
def test_an_administrator_who_is_not_the_owner_has_no_reach_into_a_store(db, make):
    """Every route that names a store or its content answers an administrator as a stranger."""
    import re as regex

    from fastapi.testclient import TestClient
    from src.api.entities_api.dependencies import get_api_key

    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    owner, administrator = make.user(), make.user(is_admin=True)
    store = _store(db, owner)
    shapes = {
        ("POST", "/files"): {
            "json": {"file_id": "f", "file_name": "n", "file_path": "p"}
        },
        ("PATCH", "/files/{file_id}"): {"json": {"status": "completed"}},
        ("POST", "/vectors"): {
            "json": {"texts": ["x"], "vectors": [[0.5]], "meta_data": [{}]}
        },
        ("POST", "/search"): {"json": {"query_vector": [0.5]}},
        ("DELETE", "/files"): {"params": {"file_path": "x"}},
    }

    def ask(user):
        app.dependency_overrides[get_api_key] = lambda: principal(user.id)
        client = TestClient(app, raise_server_exceptions=False)
        answers = {}
        for route in app_routes(app):
            path = getattr(route, "path", "")
            if not (
                path.startswith("/v1/vector-stores/{vector_store_id}")
                or path == "/v1/vector-stores/lookup/collection"
            ):
                continue
            url = path.replace("{vector_store_id}", store.id).replace("{file_id}", "f")
            suffix = regex.sub(r"^/v1/vector-stores/\{vector_store_id\}", "", path)
            for method in sorted(set(route.methods) - {"HEAD", "OPTIONS"}):
                shape = dict(shapes.get((method, suffix), {}))
                if path.endswith("/lookup/collection"):
                    shape["params"] = {"name": store.collection_name}
                reply = client.request(method, url, **shape)
                answers[(method, path)] = reply.status_code
        return answers

    refused = ask(administrator)

    assert len(refused) >= 11, sorted(refused)
    assert {key: status for key, status in refused.items() if status != 404} == {}
    db.expire_all()
    assert db.get(VectorStore, store.id).deleted_at is None
    app.dependency_overrides[get_api_key] = lambda: principal(owner.id)
    reply = TestClient(app).get(f"/v1/vector-stores/{store.id}")
    assert reply.status_code == 200


# --- Process: what a download makes a browser do (INV-KNW-08) --------------------------------


@pytest.mark.invariant("INV-KNW-08")
def test_a_download_runs_nothing_on_the_platforms_origin(db, make, files, signing):
    """A tenant or a model writes the file and chooses its type: a link must not make a browser
    run it on the origin that serves the API."""
    owner = make.user()

    def served(mime_type):
        stored = _stored_file(db, make, owner, mime_type=mime_type)
        _, minted = _mint(db, owner, stored.id)
        answered = download_file(db=db, **_params(minted["signed_url"]))
        headers = answered.headers
        assert headers["x-content-type-options"] == "nosniff"
        return headers["content-disposition"].split(";")[0], headers.get(
            "content-security-policy"
        )

    shown = ("image/png", "image/jpeg", "image/gif", "image/webp", "text/plain")
    for mime_type in (*shown, "Text/Plain; charset=utf-8"):
        assert served(mime_type) == ("inline", "default-src 'none'; sandbox"), mime_type
    assert served("application/pdf") == ("inline", None)

    active = ("text/html", "image/svg+xml", "text/javascript", "application/xhtml+xml")
    for mime_type in (*active, "text/xml", "application/xml", "text/markdown", None):
        assert served(mime_type) == ("attachment", None), mime_type


class _OneObjectBucket:
    """S3 as boto3 sees it, for reading one object."""

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(CONTENT)}


@pytest.fixture(params=["samba", "local", "s3"])
def stored_in(request, files, monkeypatch, tmp_path):
    """A way to store a file in each of the backends that a download reads."""
    if request.param == "local":
        monkeypatch.setenv("STORAGE_BACKEND", "local")
        monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(tmp_path))
    if request.param == "s3":
        from projectdavid_services.storage.config import load_storage_config
        from projectdavid_services.storage.s3_backend import S3StorageBackend

        config = load_storage_config({"STORAGE_BACKEND": "s3", "STORAGE_S3_BUCKET": "bucket",
                                      "STORAGE_S3_REGION": "eu-west-1"})
        backend = S3StorageBackend(config, client=_OneObjectBucket())
        module = importlib.import_module("projectdavid_services.services.file_service")
        monkeypatch.setattr(module, "get_storage_backend", lambda *a, **k: backend)

    def store(db, make, owner, **overrides):
        row = _stored_file(db, make, owner, system=request.param, **overrides)
        if request.param == "local":
            (tmp_path / f"{row.id}_notes.txt").write_bytes(CONTENT)
        return row

    return store


def _body(answered):
    async def read():
        return b"".join([chunk async for chunk in answered.body_iterator])

    return asyncio.run(read())


@pytest.mark.invariant("INV-KNW-08")
def test_a_link_that_asks_to_save_saves_every_type_and_cannot_be_turned_into_one_that_shows(
    db, make, signing, stored_in
):
    owner = make.user()

    def disposition(params):
        answered = download_file(db=db, **params)
        assert answered.headers["x-content-type-options"] == "nosniff"
        assert _body(answered) == CONTENT
        return answered.headers["content-disposition"].split(";")[0]

    types = ("image/png", "application/pdf", "text/plain", "text/html", None)
    for mime_type in types:
        stored = stored_in(db, make, owner, mime_type=mime_type)
        _, minted = _mint(db, owner, stored.id, as_attachment=True)
        saving = _params(minted["signed_url"])
        assert saving["as_attachment"] == ["true"], minted["signed_url"]
        assert disposition(saving) == "attachment", mime_type

        # A link that does not ask is what it was: no new field, and the same signature as before.
        _, plain = _mint(db, owner, stored.id)
        assert "as_attachment" not in plain["signed_url"]

    # The choice is under the signature: neither taken away, turned round nor added.
    for without in (
        {key: value for key, value in saving.items() if key != "as_attachment"},
        {**saving, "as_attachment": ["false"]},
        {**_params(plain["signed_url"]), "as_attachment": ["true"]},
    ):
        assert _download(db, **without)[0] == 403, without
    # ``false`` says what leaving it out says.
    shown = {**_params(plain["signed_url"]), "as_attachment": ["false"]}
    assert _download(db, **shown)[0] is None


@pytest.mark.invariant("INV-KNW-08")
def test_the_choice_to_save_is_read_from_the_address_once_and_as_written(
    db, make, files, signing
):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    router = importlib.import_module("src.api.entities_api.routers.files_router")
    app = FastAPI()
    app.include_router(router.router, prefix="/v1")
    app.dependency_overrides[router.get_db] = lambda: db

    owner = make.user()
    stored = _stored_file(db, make, owner, mime_type="image/png")
    _, minted = _mint(db, owner, stored.id, as_attachment=True)
    address = minted["signed_url"].removeprefix("https://files.invalid")
    client = TestClient(app)

    saved = client.get(address)
    assert saved.status_code == 200, saved.text
    assert saved.headers["content-disposition"].startswith("attachment")
    assert saved.content == CONTENT
    for spoiled in (
        address + "&as_attachment=false",
        address + "&as_attachment=true",
        address.replace("as_attachment=true", "as_attachment=True"),
        address.replace("as_attachment=true", "as_attachment=1"),
        address.replace("as_attachment=true", "as_attachment="),
    ):
        assert client.get(spoiled).status_code == 422, spoiled


@pytest.mark.invariant("INV-KNW-10")
def test_any_name_is_stored_and_downloads_or_is_refused(
    db, make, files, signing, monkeypatch, tmp_path
):
    """A name is the client's text: it must reach neither the file system nor a header raw."""
    from starlette.datastructures import Headers, UploadFile

    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(tmp_path))
    owner = make.user()

    def upload(name):
        sent = UploadFile(
            file=io.BytesIO(CONTENT),
            filename=name,
            headers=Headers({"content-type": "text/plain"}),
        )
        return outcome(
            upload_file_endpoint,
            purpose="assistants",
            file=sent,
            db=db,
            auth_key=principal(owner.id),
        )

    # characters that a share refuses, another script, and a name too long for a file system
    for name in ('a:b*c?d<e>f"g|h.txt', "報告書.txt", "x" * 252 + ".txt"):
        status, created = upload(name)
        assert status is None, (name, status)
        stored = db.query(FileStorage).filter_by(file_id=created.id).one()
        assert re.fullmatch(r"[A-Za-z0-9._-]{1,150}", stored.storage_path), name

        _, minted = _mint(db, owner, created.id, use_real_filename=True)
        answered = download_file(db=db, **_params(minted["signed_url"]))
        header = answered.headers["content-disposition"]
        assert header.isascii() and header.count('"') == 2, header
        real = header.partition("filename*=UTF-8''")[2]
        assert (unquote(real) if real else header.split('"')[1]) == name

    before = db.query(FileStorage).count()
    status, refused = upload("x" * 253 + ".txt")
    assert status == 400, refused
    assert db.query(FileStorage).count() == before


@pytest.mark.invariant("INV-KNW-09")
def test_a_download_link_reaches_no_trace(db, monkeypatch, signing, capsys, caplog):
    """The signature in a link's address lets anyone who reads it fetch the file."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )
    from src.api.entities_api.observability import tracing

    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)  # this test reads the spans
    exporter = InMemorySpanExporter()
    monkeypatch.setattr(tracing, "OTLPSpanExporter", lambda: exporter)
    monkeypatch.setattr(tracing, "BatchSpanProcessor", SimpleSpanProcessor)
    app = FastAPI()
    tracing.setup_tracing(app)
    router = importlib.import_module("src.api.entities_api.routers.files_router").router
    app.include_router(router, prefix="/v1")

    @app.get("/v1/other")
    def other():
        return {}

    client = TestClient(app)
    signature = "5e1f" * 16
    address = (
        f"/v1/files/download?file_id=file_x&expires=99999999999&signature={signature}"
    )
    assert client.get(address).status_code == 403
    assert client.get("/v1/other?page=2").status_code == 200

    spans = exporter.get_finished_spans()
    told = [f"{span.name} {dict(span.attributes or {})}" for span in spans]
    assert any("/v1/other" in line for line in told)  # requests are traced
    assert not any(signature in line for line in told)
    printed = capsys.readouterr()
    assert signature not in printed.out + printed.err + caplog.text


@pytest.mark.invariant("INV-KNW-09")
def test_no_shipped_proxy_writes_a_download_link_to_its_access_log(code_root):
    """nginx logs a request's whole address unless the log is turned off for that request."""
    configurations = [
        path
        for path in sorted(code_root.rglob("nginx.conf"))
        if "tests" not in path.relative_to(code_root).parts
    ]
    assert configurations, "no shipped proxy is found"
    for path in configurations:
        text = path.read_text(encoding="utf-8")
        logs = re.findall(r"^\s*access_log\s+([^;]+);", text, re.MULTILINE)
        assert logs, f"{path}: the default access log records every address"
        for log in logs:
            condition = re.search(r"\bif=(\$\w+)", log)
            assert log.strip() == "off" or condition, f"{path}: {log}"
            if condition:
                named = re.escape(condition.group(1))
                table = re.search(rf"map \$uri {named} \{{([^}}]*)\}}", text)
                assert table, path
                assert re.search(r"/v1/files/download\s+0;", table.group(1)), path


@pytest.mark.invariant("INV-KNW-14")
def test_no_published_text_promises_to_restore_a_deleted_store_or_file(code_root):
    """A tenant who deletes is not told that it can be undone: nothing restores."""
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    paths = app.openapi()["paths"]
    assert not [path for path in paths if "restore" in path]
    told = paths["/v1/vector-stores/{vector_store_id}"]["delete"]["description"]
    assert "Nothing brings it back" in told
    daemons = code_root / "apps/core/src/api/entities_api/daemons"
    for name in ("purge_soft_deleted_files.py", "purge_soft_deleted_vector_stores.py"):
        text = " ".join((daemons / name).read_text().split())
        assert "No route restores a deleted" in text, name
        assert "restore is possible" not in text, name


@pytest.mark.invariant("INV-KNW-01")
def test_every_way_of_the_file_service_to_a_file_asks_for_its_owner():
    """No method reads or removes a file by its id alone, and the service drops no record."""
    from projectdavid_services.services.file_service import FileService
    from src.api.entities_api.services.native_execution_service import (
        NativeExecutionService,
    )

    by_id = {}
    for name in vars(FileService):
        method = getattr(FileService, name)
        if name.startswith("_") or not callable(method):
            continue
        parameters = inspect.signature(method).parameters
        if "file_id" in parameters:
            by_id[name] = parameters.get("user_id")
    assert {"get_file_by_id", "soft_delete_file_by_id"} <= set(by_id)
    for name, owner in by_id.items():
        assert owner is not None, name
        assert owner.kind is owner.KEYWORD_ONLY and owner.default is owner.empty, name
    # records leave through the purge programs and account erasure, which remove the bytes first
    assert "db.delete(" not in inspect.getsource(FileService)
    readers = [name for name in vars(NativeExecutionService) if "base64" in name]
    for name in readers:
        parameters = inspect.signature(getattr(NativeExecutionService, name)).parameters
        owner = parameters.get("user_id")
        assert owner is not None, name
        assert owner.kind is owner.KEYWORD_ONLY and owner.default is owner.empty, name


@pytest.mark.invariant("INV-KNW-15")
def test_a_chosen_id_says_nothing_about_another_tenant(db, make, monkeypatch):
    """A store id and a record id that a caller sends name their own request only (GAP-188)."""
    from unittest.mock import MagicMock

    routes = importlib.import_module("src.api.entities_api.routers.vectors_router")

    monkeypatch.setattr(routes, "get_vector_runtime", lambda: MagicMock())
    first, second = make.user(), make.user()
    _store(db, first, id="vs_made_before", embedding_model=None)

    def create(owner, named):
        data = routes.StoreCreate(
            shared_id=named, name="docs", vector_size=4, distance_metric="COSINE"
        )
        caller = principal(owner.id)
        return outcome(
            routes.create_vector_store, data, owner_id=None, db=db, auth_key=caller
        )

    mine, theirs = create(first, "vs_chosen"), create(second, "vs_chosen")
    assert mine[0] is None and theirs[0] is None  # as for a name that nobody used
    assert len({mine[1].id, theirs[1].id, "vs_chosen"}) == 3
    assert create(first, "vs_chosen")[0] == 409  # one's own, sent again
    assert create(second, "vs_made_before")[0] is None
    assert create(first, "vs_made_before")[0] == 409

    def record(owner, store_id, named):
        data = routes.RawAttachmentCreate(
            file_id=named, file_name="a.txt", file_path=f"files/{named}"
        )
        caller = principal(owner.id)
        return outcome(
            routes.add_file, data, vector_store_id=store_id, db=db, auth_key=caller
        )

    a = _store(db, first, embedding_model=None)
    b = _store(db, second, embedding_model=None)
    db.add(
        VectorStoreFile(
            id="rec_made_before", vector_store_id=a.id, file_name="x", file_path="x"
        )
    )
    db.commit()
    assert record(first, a.id, "report")[0] is None
    assert record(second, b.id, "report")[0] is None
    assert record(second, b.id, "rec_made_before")[0] is None
    assert record(first, a.id, "report")[0] == 409
    # the name that the caller sent still finds the record in its path
    owner = principal(first.id)
    status, found = outcome(routes.get_file, a.id, "report", db=db, auth_key=owner)
    assert status is None and found.file_name == "a.txt" and found.id != "report"
    # a record that was made under its name keeps it, and no second one takes the name
    status, kept = outcome(
        routes.get_file, a.id, "rec_made_before", db=db, auth_key=owner
    )
    assert status is None and kept.id == "rec_made_before"
    assert record(first, a.id, "rec_made_before")[0] == 409


@pytest.mark.invariant("INV-KNW-13")
def test_the_vector_runtime_is_made_once_and_the_store_cap_is_read_each_time(
    monkeypatch,
):
    """The process keeps one client of the vector database; the cap follows its setting."""
    routes = importlib.import_module("src.api.entities_api.routers.vectors_router")

    made = []
    monkeypatch.setattr(
        routes, "VectorStoreManager", lambda: made.append(1) or len(made)
    )
    routes.get_vector_runtime.cache_clear()
    try:
        assert routes.get_vector_runtime() == routes.get_vector_runtime() == 1
    finally:
        routes.get_vector_runtime.cache_clear()
    for cap in (3, 4):
        monkeypatch.setenv("VECTOR_STORE_MAX_PER_OWNER", str(cap))
        assert routes.max_stores_per_owner() == cap


def _enrolled(db, payer, **state):
    """An owner of metered vector storage whose renewal was refused, unless told otherwise."""
    from projectdavid_orm.projectdavid_orm.models import User

    row = dict(
        payer=payer, enrolled_at_us=1, enrollment_digest="0" * 64, phase="closed"
    )
    row |= dict(funded_until_us=1, ack_seq=0, indexed_bytes=0, cursor_us=1)
    row |= dict(settled_through_us=0, last_cutoff_us=0, quoted_at_us=1) | state
    db.execute(User.metadata.tables["pd_storage_billing_owners"].insert().values(**row))
    db.commit()


@pytest.mark.invariant("INV-KNW-16")
def test_an_owner_without_funds_is_told_so_and_nothing_is_encoded_for_them(
    db, make, lifecycle, clock, monkeypatch
):
    routes = importlib.import_module("src.api.entities_api.routers.vectors_router")
    searching = importlib.import_module(
        "src.api.entities_api.services.ingestion.text_search"
    )
    monkeypatch.setenv("VECTOR_INVENTORY_SHADOW", "1")
    monkeypatch.setattr(routes, "get_vector_runtime", lambda: None)

    def encode(**_query):
        raise AssertionError("encoded for an owner without funds")

    monkeypatch.setattr(searching, "encode_query", encode)
    owner, waiting = make.user(), make.user()
    native, raw = _store(db, owner), _store(db, owner, embedding_model=None)
    cut_off = _store(db, waiting, embedding_model=None)
    association = lifecycle.admit(owner.id, native.id, make.file(owner).id)
    _enrolled(db, owner.id)
    _enrolled(db, waiting.id, quoted_at_us=None)

    def status(call, data, store, who):
        more = {"idempotency_key": None} if call is routes.upsert_vectors else {}
        return outcome(call, data, store.id, db=db, auth_key=principal(who.id), **more)

    nothing = [0.0] * VECTOR_SIZE
    by_vector = routes.VectorSearch(query_vector=nothing)
    write = routes.VectorUpsert(texts=["a"], vectors=[nothing], metadata=[{}])
    by_text = routes.TextSearch(query_text="what")
    assert status(routes.search_vectors, by_text, native, owner)[0] == 402
    assert status(routes.search_vectors, by_vector, raw, owner)[0] == 402
    assert status(routes.upsert_vectors, write, raw, owner)[0] == 402
    # cut off and not yet renewed is no refusal: it is answered as unavailable
    assert status(routes.search_vectors, by_vector, cut_off, waiting)[0] == 503

    # the file waits: it is not claimed, so it is neither parsed nor embedded
    assert lifecycle.claim(owner.id, association) is None
    db.expire_all()
    row = db.get(VectorStoreFile, association)
    assert (row.status, row.attempt_count) == (StatusEnum.queued, 0)
    assert row.next_attempt_at == clock["now"] + 300


@pytest.mark.invariant("INV-KNW-16")
def test_a_refused_renewal_is_told_apart_from_a_cut_off(db, make):
    from unittest.mock import MagicMock

    funding = importlib.import_module(
        "src.api.entities_api.services.ingestion.storage_entitlement"
    )
    owner = make.user()
    _enrolled(db, owner.id, phase="renewing", renewal_id="r1", quoted_at_us=5)
    bridge = MagicMock()
    bridge.grant.side_effect = funding.StorageCreditUnavailable("refused")

    row = funding.owner(db, owner.id)
    assert funding._renew(db, bridge, row, None, quarantined=False) == "denied"
    row = funding.owner(db, owner.id)
    assert (row.phase, row.quoted_at_us, row.renewal_id) == ("closed", 5, None)
    with pytest.raises(funding.StorageCreditUnavailable):
        funding.require_read(db, owner.id)


@pytest.mark.invariant("INV-KNW-17")
def test_bytes_that_an_upload_left_behind_are_removed_a_day_later(
    db, make, local_storage, monkeypatch, tmp_path
):
    """Stopped between the write and the commit, then found by the key that the upload writes."""
    from projectdavid_services.storage import get_storage_backend

    sweeping = importlib.import_module("src.api.entities_api.services.orphaned_uploads")
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(tmp_path / "objects"))
    (tmp_path / "objects").mkdir()
    (tmp_path / "objects" / "written-by-another-part.txt").write_bytes(b"x")
    owner = make.user()
    status, kept = _upload(db, owner, 4)
    assert status is None

    def stop():
        raise RuntimeError("the process stops before its commit")

    monkeypatch.setattr(db, "commit", stop)
    assert _upload(db, owner, 5, "lost.txt")[0] == 500
    monkeypatch.undo()
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(tmp_path / "objects"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    backend = get_storage_backend("local")
    stored = db.query(FileStorage).filter_by(file_id=kept.id).one().storage_path
    assert len(backend.list_keys("")) == 3 and db.query(FileStorage).count() == 1

    assert sweeping.sweep_orphaned_uploads(db, backend) == 0  # may still be in flight
    later = datetime.utcnow() + timedelta(days=2)
    assert sweeping.sweep_orphaned_uploads(db, backend, now=later) == 1
    assert set(backend.list_keys("")) == {stored, "written-by-another-part.txt"}


@pytest.mark.invariant("INV-KNW-17")
def test_the_purge_program_removes_stopped_uploads_only_where_the_operator_says_so(
    db, monkeypatch
):
    daemon = importlib.import_module(
        "src.api.entities_api.daemons.purge_soft_deleted_files"
    )
    sweeping = importlib.import_module("src.api.entities_api.services.orphaned_uploads")
    files = importlib.import_module("src.api.entities_api.services.file_service")
    from types import SimpleNamespace

    asked = []
    monkeypatch.setattr(
        sweeping,
        "sweep_orphaned_uploads",
        lambda session, backend, *, dry_run: asked.append(dry_run) or 1,
    )
    monkeypatch.setattr(
        files.FileService,
        "_resolve_write_backend",
        lambda self: SimpleNamespace(close=lambda: None),
    )

    def sweep(remove, dry_run=False):
        monkeypatch.setattr(daemon, "_swept_on", None)
        monkeypatch.setattr(daemon, "DRY_RUN", dry_run)
        if remove is None:
            monkeypatch.delenv("PURGE_ORPHANED_UPLOADS", raising=False)
        else:
            monkeypatch.setenv("PURGE_ORPHANED_UPLOADS", remove)
        daemon.sweep_uploads(db)
        return asked.pop()

    # A removal can't be undone: without the operator's word, what is found is only counted.
    assert sweep(None) is True
    assert sweep("false") is True
    assert sweep("true") is False
    assert sweep("true", dry_run=True) is True


# --- INV-KNW-18 -------------------------------------------------------------------------------


@pytest.mark.invariant("INV-KNW-18")
def test_the_ingestion_worker_reads_what_the_api_stores_and_no_other_user_does(
    tmp_path, code_root
):
    from projectdavid_services.storage.local_backend import LocalStorageBackend

    backend = LocalStorageBackend(str(tmp_path / "share"))
    upload = tmp_path / "upload.txt"
    upload.write_text("a page")
    keys = ("pd-up-20260101-file_a_upload.txt", "artifacts/file_b")
    backend.put_file(str(upload), keys[0])
    backend.put_bytes(b"bytes", keys[1])

    for key in keys:
        mode = stat.S_IMODE((tmp_path / "share" / key).stat().st_mode)
        assert mode == 0o640, (key, oct(mode))
    # The worker's image runs as a user of its own: each stack makes it a member of the group
    # that the API writes in (root's, since the API runs as root).
    platform = code_root / "packages/platform"
    for path in (
        platform / "docker-compose.yml",
        platform / "projectdavid_platform/docker-compose.yml",
    ):
        services = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]
        assert services["ingestion-worker"]["group_add"] == ["0"], path
        assert "user" not in services["api"], path


@pytest.mark.invariant("INV-KNW-01", "INV-KNW-02")
def test_internal_readers_enforce_live_ownership(db, make, files, monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import Mock

    from projectdavid_common.schemas.enums import StatusEnum
    from sqlalchemy.orm import sessionmaker
    from src.api.entities_api.services import coding_workspaces
    from src.api.training.db import database
    from src.api.training.models.models import Dataset
    from src.api.training.services import dataset_service

    owner, stranger = make.user(), make.user()
    live = _stored_file(db, make, owner)
    deleted = _stored_file(db, make, owner)
    soft_delete_source(db, owner.id, deleted.id)
    db.commit()

    # FileService.get_file_as_base64_internal enforces required owner and live row.
    assert files.get_file_as_base64_internal(live.id, user_id=owner.id) is not None
    assert files.get_file_as_base64_internal(live.id, user_id=stranger.id) is None
    assert files.get_file_as_base64_internal(live.id, user_id="") is None
    assert files.get_file_as_base64_internal(live.id, user_id="   ") is None
    assert files.get_file_as_base64_internal(deleted.id, user_id=owner.id) is None
    assert files.get_file_as_base64_internal("file_missing", user_id=owner.id) is None

    # coding_workspaces.fetch_archive independently enforces ownership before storage.
    backend_factory = Mock(side_effect=AssertionError("storage must not be opened"))
    monkeypatch.setattr(
        "projectdavid_services.storage.get_storage_backend", backend_factory
    )
    for target_id, asker in (
        (live.id, stranger.id),
        (live.id, ""),
        (live.id, "   "),
        (deleted.id, owner.id),
        ("file_missing", owner.id),
    ):
        with pytest.raises(coding_workspaces.WorkspaceFailure) as exc:
            coding_workspaces.fetch_archive(
                db, target_id, tmp_path / "out.zip", limit=100, owner_id=asker
            )
        assert (exc.value.status_code, exc.value.text) == (404, "File not found")
    backend_factory.assert_not_called()

    # dataset_service._run_preparation rejects foreign, deleted, and mismatched files.
    bound = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    monkeypatch.setattr(database, "SessionLocal", bound)
    monkeypatch.setattr(
        dataset_service,
        "_get_samba_client",
        lambda: SimpleNamespace(
            download_file_to_bytes=Mock(
                side_effect=AssertionError("storage must not be opened")
            )
        ),
    )
    foreign = _stored_file(db, make, stranger)
    for idx, (ds_file_id, req_file_id) in enumerate(
        (
            (foreign.id, foreign.id),
            (deleted.id, deleted.id),
            (live.id, foreign.id),
        ),
        start=1,
    ):
        ds_id = f"ds_own_{idx}"
        make._add(
            Dataset(
                id=ds_id,
                user_id=owner.id,
                file_id=ds_file_id,
                name="t",
                format="chatml",
                status=StatusEnum.processing,
                created_at=1,
                updated_at=1,
                config={},
            )
        )
        asyncio.run(dataset_service._run_preparation(ds_id, req_file_id, "chatml"))
        db.expire_all()
        stored = db.get(Dataset, ds_id)
        assert stored.status == StatusEnum.failed
        assert (
            stored.config["preparation_error"] == "Dataset source file is unavailable."
        )
