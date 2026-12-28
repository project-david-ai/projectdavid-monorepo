"""Unit tests for durable storage config, local, S3, and legacy Samba adapters."""

from __future__ import annotations

import hashlib
import io
from unittest.mock import Mock

import pytest

from projectdavid_services.storage import (
    StorageConfig,
    StorageConfigurationError,
    StorageIntegrityError,
    StorageInvalidKeyError,
    StorageNotFoundError,
    StorageSizeLimitError,
    StorageUnavailableError,
    load_storage_config,
    normalize_storage_key,
)
from projectdavid_services.storage.local_backend import LocalStorageBackend
from projectdavid_services.storage.s3_backend import S3StorageBackend
from projectdavid_services.storage.samba_backend import SambaStorageBackend


class _FakeS3Error(Exception):
    def __init__(self, code: str, message: str = "internal bucket secret"):
        super().__init__(message)
        self.response = {"Error": {"Code": code, "Message": message}}


class _FakeStreamingBody:
    def __init__(self, data: bytes):
        self._buf = io.BytesIO(data)
        self.closed = False

    def read(self, amt: int = -1) -> bytes:
        return self._buf.read(amt)

    def close(self) -> None:
        self.closed = True


class _InMemoryS3Client:
    def __init__(self):
        self.objects: dict[str, dict] = {}
        self.versions: dict[str, list[dict]] = {}
        self.last_put_kwargs: dict | None = None
        self.head_bucket_ok = True

    def put_object(self, **kwargs):
        self.last_put_kwargs = kwargs
        key = kwargs["Key"]
        body = kwargs["Body"]
        data = body.read() if hasattr(body, "read") else bytes(body)
        version_id = f"v{len(self.versions.get(key, [])) + 1}"
        entry = {
            "data": data,
            "ContentLength": len(data),
            "ContentType": kwargs.get("ContentType"),
            "Metadata": dict(kwargs.get("Metadata") or {}),
            "VersionId": version_id,
        }
        self.objects[key] = entry
        self.versions.setdefault(key, []).append(entry)
        return {"VersionId": version_id}

    def upload_file(self, filename, bucket, key, ExtraArgs=None):
        with open(filename, "rb") as handle:
            data = handle.read()
        self.put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            ContentType=(ExtraArgs or {}).get("ContentType"),
            Metadata=(ExtraArgs or {}).get("Metadata") or {},
        )

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise _FakeS3Error("NoSuchKey")
        entry = self.objects[Key]
        return {
            "Body": _FakeStreamingBody(entry["data"]),
            "ContentLength": entry["ContentLength"],
            "ContentType": entry["ContentType"],
            "Metadata": dict(entry["Metadata"]),
            "VersionId": entry["VersionId"],
        }

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise _FakeS3Error("404")
        entry = self.objects[Key]
        return {
            "ContentLength": entry["ContentLength"],
            "ContentType": entry["ContentType"],
            "Metadata": dict(entry["Metadata"]),
            "VersionId": entry["VersionId"],
        }

    def list_objects_v2(self, Bucket, Prefix="", ContinuationToken=None):
        matched = sorted(k for k in self.objects if k.startswith(Prefix))
        start = int(ContinuationToken or 0)
        page = matched[start : start + 2]
        nxt = start + 2
        return {
            "Contents": [{"Key": k} for k in page],
            "IsTruncated": nxt < len(matched),
            "NextContinuationToken": str(nxt) if nxt < len(matched) else None,
        }

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def list_object_versions(
        self, Bucket, Prefix="", KeyMarker=None, VersionIdMarker=None
    ):
        versions = []
        for key, items in self.versions.items():
            if key.startswith(Prefix):
                for item in items:
                    versions.append({"Key": key, "VersionId": item["VersionId"]})
        return {"Versions": versions, "DeleteMarkers": [], "IsTruncated": False}

    def delete_objects(self, Bucket, Delete):
        for target in Delete["Objects"]:
            key = target["Key"]
            vid = target["VersionId"]
            if key in self.versions:
                self.versions[key] = [
                    v for v in self.versions[key] if v["VersionId"] != vid
                ]
                if not self.versions[key]:
                    self.versions.pop(key, None)
                    self.objects.pop(key, None)
        return {"Deleted": Delete["Objects"]}

    def head_bucket(self, Bucket):
        if not self.head_bucket_ok:
            raise _FakeS3Error("AccessDenied")


# --- Configuration -------------------------------------------------------------------------


def test_config_defaults_to_local_without_aws_requirements():
    cfg = load_storage_config({})
    assert cfg.backend == "local"
    assert cfg.local_root == "./shared_data"


def test_config_uses_shared_path_when_local_root_unset():
    cfg = load_storage_config({"SHARED_PATH": "/mnt/custom"})
    assert cfg.backend == "local"
    assert cfg.local_root == "/mnt/custom"


@pytest.mark.parametrize("bad_backend", ["gcs", "azure", "unknown"])
def test_config_rejects_invalid_backend_without_fallback(bad_backend):
    with pytest.raises(StorageConfigurationError):
        load_storage_config({"STORAGE_BACKEND": bad_backend})


def test_config_s3_requires_bucket_and_region():
    with pytest.raises(StorageConfigurationError):
        load_storage_config({"STORAGE_BACKEND": "s3", "STORAGE_S3_REGION": "eu-west-1"})
    with pytest.raises(StorageConfigurationError):
        load_storage_config({"STORAGE_BACKEND": "s3", "STORAGE_S3_BUCKET": "my-bucket"})


def test_config_s3_rejects_insecure_endpoint_unless_opted_in():
    env = {
        "STORAGE_BACKEND": "s3",
        "STORAGE_S3_BUCKET": "my-bucket",
        "STORAGE_S3_REGION": "eu-west-1",
        "STORAGE_S3_ENDPOINT_URL": "http://localhost:9000",
    }
    with pytest.raises(StorageConfigurationError):
        load_storage_config(env)
    cfg = load_storage_config({**env, "STORAGE_S3_ALLOW_INSECURE_ENDPOINT": "true"})
    assert cfg.s3_endpoint_url == "http://localhost:9000"


@pytest.mark.parametrize(
    "bad_key", ["", "/abs", "../escape", "a/../b", "a\\b", "a*b", "a:b"]
)
def test_normalize_storage_key_rejects_unsafe_keys(bad_key):
    with pytest.raises(StorageInvalidKeyError):
        normalize_storage_key(bad_key)


# --- Local backend -------------------------------------------------------------------------


def test_local_backend_roundtrip_atomic_and_integrity(tmp_path):
    backend = LocalStorageBackend(str(tmp_path / "store"))
    src = tmp_path / "input.bin"
    payload = b"durable local payload"
    src.write_bytes(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()

    meta = backend.put_file(
        str(src),
        "file_1_input.bin",
        content_type="application/octet-stream",
        sha256_hex=expected_sha,
        expected_size=len(payload),
    )
    assert meta.size == len(payload)
    assert meta.sha256_hex == expected_sha
    assert backend.exists("file_1_input.bin")
    assert backend.get_bytes("file_1_input.bin") == payload
    assert (
        backend.get_bytes_bounded("file_1_input.bin", max_bytes=len(payload)) == payload
    )
    with pytest.raises(StorageSizeLimitError):
        backend.get_bytes_bounded("file_1_input.bin", max_bytes=len(payload) - 1)

    dst = tmp_path / "out.bin"
    backend.download_to_path("file_1_input.bin", str(dst))
    assert dst.read_bytes() == payload
    assert b"".join(backend.open_stream("file_1_input.bin", chunk_size=4)) == payload
    assert backend.list_keys("file_1") == ["file_1_input.bin"]
    assert backend.health_check() is True

    backend.delete("file_1_input.bin")
    assert not backend.exists("file_1_input.bin")
    with pytest.raises(StorageNotFoundError):
        backend.delete("file_1_input.bin")
    backend.delete("file_1_input.bin", missing_ok=True)


def test_local_backend_with_a_missing_root_reports_unhealthy(tmp_path):
    assert LocalStorageBackend(str(tmp_path / "gone")).health_check() is False


def test_local_backend_rejects_checksum_mismatch_and_directory_targets(tmp_path):
    backend = LocalStorageBackend(str(tmp_path / "store"))
    src = tmp_path / "input.txt"
    src.write_bytes(b"abc")
    with pytest.raises(StorageIntegrityError):
        backend.put_file(str(src), "file_bad.txt", sha256_hex="0" * 64)
    assert not (tmp_path / "store" / "file_bad.txt").exists()

    (tmp_path / "store").mkdir(parents=True, exist_ok=True)
    (tmp_path / "store" / "folder").mkdir()
    with pytest.raises(StorageUnavailableError):
        backend.exists("folder")


# --- S3 backend ----------------------------------------------------------------------------


def test_s3_backend_roundtrip_prefix_bounded_and_versioned_delete(tmp_path):
    fake_client = _InMemoryS3Client()
    cfg = StorageConfig(
        backend="s3",
        s3_bucket="pd-test-bucket",
        s3_region="eu-west-1",
        s3_prefix="prod/files",
        s3_hard_delete_versions=True,
    )
    backend = S3StorageBackend(cfg, client=fake_client)
    src = tmp_path / "doc.txt"
    payload = b"hello from s3"
    src.write_bytes(payload)

    meta = backend.put_file(str(src), "file_42_doc.txt", content_type="text/plain")
    assert "prod/files/file_42_doc.txt" in fake_client.objects
    assert fake_client.last_put_kwargs["ServerSideEncryption"] == "AES256"
    assert "ChecksumSHA256" in fake_client.last_put_kwargs
    assert meta.sha256_hex == hashlib.sha256(payload).hexdigest()

    backend.put_bytes(b"second", "file_43_b.txt")
    backend.put_bytes(b"third", "file_44_c.txt")
    assert backend.list_keys() == [
        "file_42_doc.txt",
        "file_43_b.txt",
        "file_44_c.txt",
    ]
    assert (
        backend.get_bytes_bounded("file_42_doc.txt", max_bytes=len(payload)) == payload
    )
    with pytest.raises(StorageSizeLimitError):
        backend.get_bytes_bounded("file_42_doc.txt", max_bytes=4)

    dst = tmp_path / "downloaded.txt"
    backend.download_to_path("file_42_doc.txt", str(dst))
    assert dst.read_bytes() == payload

    assert backend.health_check() is True
    fake_client.head_bucket_ok = False
    assert backend.health_check() is False

    backend.delete("file_42_doc.txt")
    assert "prod/files/file_42_doc.txt" not in fake_client.versions
    assert not backend.exists("file_42_doc.txt")


def test_s3_backend_download_detects_checksum_mismatch_without_leaving_file(tmp_path):
    fake_client = _InMemoryS3Client()
    cfg = StorageConfig(backend="s3", s3_bucket="pd-test-bucket", s3_region="eu-west-1")
    backend = S3StorageBackend(cfg, client=fake_client)
    backend.put_bytes(b"good", "file_1.txt")
    fake_client.objects["file_1.txt"]["Metadata"]["pd-sha256"] = "0" * 64

    dst = tmp_path / "out.txt"
    with pytest.raises(StorageIntegrityError):
        backend.download_to_path("file_1.txt", str(dst))
    assert not dst.exists()


# --- Legacy Samba backend ------------------------------------------------------------------


def test_samba_backend_compat_wrapper():
    client = Mock()
    client.list_files.return_value = ["file_1.txt"]
    client.download_file_to_bytes.return_value = b"abc"
    backend = SambaStorageBackend(client=client, owns_client=False)
    assert backend.exists("file_1.txt") is True
    assert backend.get_bytes("file_1.txt") == b"abc"
    backend.delete("file_1.txt", missing_ok=True)
    client.delete_file.assert_called_once_with("file_1.txt", missing_ok=True)
