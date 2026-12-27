import io
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from projectdavid_orm import File, FileStorage, User
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session

from projectdavid_services.services.file_service import FileService


@pytest.fixture
def upload_context():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    for model in (User, File, FileStorage):
        model.__table__.create(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE related_record (file_id VARCHAR(64) PRIMARY KEY "
                "REFERENCES files(id))"
            )
        )
    with Session(engine) as db:
        db.add(User(id="user_test"))
        db.commit()
        service = FileService.__new__(FileService)
        service.db = db
        service.identifier_service = Mock()
        service.identifier_service.generate_file_id.return_value = "file_test"
        service.samba_client = Mock()
        paths = []

        def upload(path, remote):
            paths.append(Path(path))
            assert Path(path).read_bytes() == b"id,total\n1,2\n"
            # the day of the write is part of the key (specs/008-knowledge, INV-KNW-17)
            assert re.fullmatch(r"pd-up-\d{8}-file_test_sales\.csv", remote), remote

        service.samba_client.upload_file.side_effect = upload
        request = SimpleNamespace(user_id="user_test", purpose="assistants")
        file = SimpleNamespace(
            filename="sales.csv",
            content_type="application/octet-stream",
            file=io.BytesIO(b"id,total\n1,2\n"),
        )
        yield service, file, request, paths
    engine.dispose()


def stage_related(db, file):
    assert db.get(File, file.id) is file
    db.execute(
        text("INSERT INTO related_record (file_id) VALUES (:id)"), {"id": file.id}
    )


def counts(db):
    return (
        len(db.scalars(select(File)).all()),
        len(db.scalars(select(FileStorage)).all()),
        db.execute(text("SELECT COUNT(*) FROM related_record")).scalar_one(),
    )


def test_existing_upload_contract(upload_context):
    service, file, request, paths = upload_context
    assert service.upload_file(file, request).id == "file_test"
    assert counts(service.db) == (1, 1, 0)
    assert file.file.closed
    assert paths and not paths[0].exists()


def test_related_rows_commit_with_file(upload_context):
    service, file, request, _ = upload_context
    assert service.upload_file(file, request, before_commit=stage_related).id == (
        "file_test"
    )
    assert counts(service.db) == (1, 1, 1)


def test_hook_rejection_rolls_back_without_upload(upload_context):
    service, file, request, _ = upload_context

    def reject(db, record):
        stage_related(db, record)
        raise HTTPException(403, "denied")

    with pytest.raises(HTTPException) as error:
        service.upload_file(file, request, before_commit=reject)
    assert error.value.status_code == 403
    assert counts(service.db) == (0, 0, 0)
    service.samba_client.upload_file.assert_not_called()
    assert file.file.closed


@pytest.mark.parametrize("return_false", [False, True])
def test_storage_failure_rolls_back_all_rows(upload_context, return_false):
    service, file, request, paths = upload_context
    original = service.samba_client.upload_file.side_effect

    def fail(path, remote):
        original(path, remote)
        if return_false:
            return False
        raise OSError("storage unavailable")

    service.samba_client.upload_file.side_effect = fail
    with pytest.raises(HTTPException) as error:
        service.upload_file(file, request, before_commit=stage_related)
    assert error.value.status_code == 500
    assert counts(service.db) == (0, 0, 0)
    written = service.samba_client.upload_file.call_args.args[1]
    service.samba_client.delete_file.assert_called_once_with(written)
    assert paths and not paths[0].exists()
    assert file.file.closed


def test_ambiguous_commit_does_not_delete_storage(upload_context, monkeypatch):
    service, file, request, _ = upload_context
    commit = service.db.commit

    def lose_acknowledgment():
        commit()
        raise OSError("commit acknowledgment lost")

    monkeypatch.setattr(service.db, "commit", lose_acknowledgment)
    with pytest.raises(HTTPException):
        service.upload_file(file, request, before_commit=stage_related)
    assert counts(service.db) == (1, 1, 1)
    service.samba_client.delete_file.assert_not_called()


@pytest.mark.parametrize("filename", ["../sales.csv", "a\\sales.csv", "/sales.csv"])
def test_unsafe_filename_rejected(upload_context, filename):
    service, file, request, _ = upload_context
    file.filename = filename
    with pytest.raises(HTTPException) as error:
        service.upload_file(file, request)
    assert error.value.status_code == 400
    assert counts(service.db) == (0, 0, 0)
    service.samba_client.upload_file.assert_not_called()
    assert file.file.closed
