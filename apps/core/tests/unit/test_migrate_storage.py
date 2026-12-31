"""Tests for checksum-verified storage migration and rollback reconciliation."""

from __future__ import annotations

import json

import pytest
from projectdavid_orm import File, FileStorage, User
from projectdavid_services.storage.local_backend import LocalStorageBackend
from sqlalchemy.engine import create_engine
from sqlalchemy.orm import Session

from src.api.entities_api.cli import migrate_storage
from src.api.entities_api.cli.migrate_storage import (
    migrate_rows,
    rollback_from_manifest,
)


@pytest.fixture
def env(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    for model in (User, File, FileStorage):
        model.__table__.create(engine)
    src = LocalStorageBackend(str(tmp_path / "src"))
    dst = LocalStorageBackend(str(tmp_path / "dst"))
    with Session(engine) as db:
        db.add(User(id="owner"))
        db.add(
            File(
                id="f1",
                object="file",
                bytes=5,
                filename="a.txt",
                purpose="assistants",
                user_id="owner",
                mime_type="text/plain",
            )
        )
        db.flush()
        db.add(
            FileStorage(
                file_id="f1",
                storage_system="samba",
                storage_path="f1_a.txt",
                is_primary=True,
            )
        )
        db.commit()
        src.put_bytes(b"hello", "f1_a.txt", content_type="text/plain")
        yield db, src, dst, tmp_path
    engine.dispose()


def test_dry_run_copies_nothing_and_records_sha256(env):
    db, src, dst, tmp_path = env
    manifest = tmp_path / "dry.jsonl"
    with manifest.open("w", encoding="utf-8") as handle:
        summary = migrate_rows(
            db,
            source_backend=src,
            target_backend=dst,
            source_system="samba",
            target_system="s3",
            execute=False,
            manifest_handle=handle,
        )
    assert summary["total"] == 1
    assert summary["copied"] == 0
    assert summary["db_updated"] == 0
    assert not (tmp_path / "dst").exists()
    record = json.loads(manifest.read_text(encoding="utf-8").strip())
    assert record["status"] == "dry_run"
    assert len(record["source_sha256"]) == 64


def test_execute_copies_verifies_updates_db_and_preserves_source(env):
    db, src, dst, tmp_path = env
    manifest = tmp_path / "run.jsonl"
    with manifest.open("w", encoding="utf-8") as handle:
        summary = migrate_rows(
            db,
            source_backend=src,
            target_backend=dst,
            source_system="samba",
            target_system="s3",
            execute=True,
            update_db=True,
            manifest_handle=handle,
        )
    assert summary["copied"] == 1
    assert summary["verified"] == 1
    assert summary["db_updated"] == 1
    assert src.exists("f1_a.txt")
    assert dst.get_bytes("f1_a.txt") == b"hello"
    row = db.query(FileStorage).one()
    assert row.storage_system == "s3"

    # Rollback detects post-cutover target-only rows before reverting.
    db.add(
        File(
            id="f2",
            object="file",
            bytes=3,
            filename="b.txt",
            purpose="assistants",
            user_id="owner",
            mime_type="text/plain",
        )
    )
    db.flush()
    db.add(
        FileStorage(
            file_id="f2",
            storage_system="s3",
            storage_path="f2_b.txt",
            is_primary=True,
        )
    )
    db.commit()
    rb = rollback_from_manifest(
        db,
        manifest_path=str(manifest),
        source_backend=src,
        target_backend=dst,
        source_system="samba",
        target_system="s3",
        execute=True,
    )
    assert rb["reverted"] == 1
    assert rb["target_only_rows"] == 1
    assert db.query(FileStorage).filter_by(file_id="f1").one().storage_system == "samba"


def test_the_program_reads_the_source_root_it_is_given(env, monkeypatch, capsys):
    """The files of an earlier root are found there, not under the root in use now."""
    from src.api.entities_api.db import database

    db, _, _, tmp_path = env
    db.query(FileStorage).one().storage_system = "local"
    db.commit()
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_LOCAL_ROOT", str(tmp_path / "in-use-now"))
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    program = ["--source-backend", "local", "--target-backend", "samba", "--dry-run"]

    def missing(*more):
        code = migrate_storage.main([*program, *more])
        return code, json.loads(capsys.readouterr().out)["missing_source"]

    assert missing("--source-local-root", str(tmp_path / "src")) == (0, 0)
    (tmp_path / "in-use-now").mkdir()
    assert missing() == (1, 1)
