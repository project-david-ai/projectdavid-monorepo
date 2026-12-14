from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from projectdavid_services import FileService

SambaClient = import_module(FileService.__module__).SambaClient


@pytest.mark.parametrize("data,accepted", [(b"abc", True), (b"abcd", False)])
def test_smb_read_has_wire_limit(data, accepted):
    samba = SambaClient.__new__(SambaClient)
    samba.share = "share"
    samba.conn = Mock()

    def retrieve(share, path, sink, *, offset, max_length):
        assert (share, path, offset, max_length) == ("share", "file", 0, 4)
        sink.write(data[:max_length])

    samba.conn.retrieveFileFromOffset.side_effect = retrieve
    if accepted:
        assert samba.download_file_to_bytes_bounded("file", max_bytes=3) == data
    else:
        with pytest.raises(ValueError):
            samba.download_file_to_bytes_bounded("file", max_bytes=3)
    samba.conn.retrieveFile.assert_not_called()


def service_for(size, owner="owner"):
    service = FileService.__new__(FileService)
    service._live_file = Mock(return_value=SimpleNamespace(bytes=size, user_id=owner))
    service.db = Mock()
    service.db.query.return_value.filter.return_value.first.return_value = (
        SimpleNamespace(storage_path="file")
    )
    service.samba_client = Mock()
    return service


@pytest.mark.parametrize(
    "size,owner,status",
    [(4, "owner", 422), (0, "owner", 422), (None, "owner", 422), (3, "other", 404)],
)
def test_metadata_rejection_before_storage(size, owner, status):
    service = service_for(size, owner)
    with pytest.raises(HTTPException) as exc:
        service.get_file_as_base64("file_1", user_id="owner", max_bytes=3)
    assert exc.value.status_code == status
    service.samba_client.download_file_to_bytes_bounded.assert_not_called()
    service.samba_client.download_file_to_bytes.assert_not_called()


@pytest.mark.parametrize("data", [b"ab", b"abcd"])
def test_storage_size_mismatch_rejected(data):
    service = service_for(3)
    service.samba_client.download_file_to_bytes_bounded.return_value = data
    with pytest.raises(HTTPException) as exc:
        service.get_file_as_base64("file_1", user_id="owner", max_bytes=3)
    assert exc.value.status_code == 422


def test_bounded_and_ordinary_reads_remain_separate():
    service = service_for(3)
    service.samba_client.download_file_to_bytes_bounded.return_value = b"abc"
    assert service.get_file_as_base64("file_1", user_id="owner", max_bytes=5) == "YWJj"
    service.samba_client.download_file_to_bytes_bounded.assert_called_once_with(
        "file", max_bytes=3
    )
    service.samba_client.download_file_to_bytes.assert_not_called()
    service.samba_client.download_file_to_bytes.return_value = b"abc"
    assert service.get_file_as_base64("file_1", user_id="owner") == "YWJj"
    service.samba_client.download_file_to_bytes.assert_called_once_with("file")
