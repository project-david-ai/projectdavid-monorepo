"""The file share's folder on Linux: Samba writes it as SAMBA_USERID, so that user needs it."""

import logging
import os
from types import SimpleNamespace

import pytest

from projectdavid_platform import start_orchestration
from projectdavid_platform.start_orchestration import Orchestrator

pytestmark = pytest.mark.skipif(not hasattr(os, "chown"), reason="POSIX ownership")


@pytest.fixture
def share(tmp_path, monkeypatch):
    """A share folder owned by us, on a Linux host, with chown recorded instead of done."""
    folder = tmp_path / "shared_data"
    folder.mkdir(mode=0o755)
    handed = []
    monkeypatch.setattr(start_orchestration._platform, "system", lambda: "Linux")
    monkeypatch.setattr(os, "chown", lambda *args: handed.append(args))
    owner = folder.stat()
    # Samba's user is somebody else, unless a test says otherwise.
    monkeypatch.setenv("SAMBA_USERID", str(owner.st_uid + 1))
    monkeypatch.setenv("SAMBA_GROUPID", str(owner.st_gid + 1))
    return SimpleNamespace(folder=folder, handed=handed, owner=owner)


def hand(folder):
    log = logging.getLogger("test_share_ownership")
    Orchestrator._hand_share_to_samba(SimpleNamespace(log=log), folder)


def test_root_hands_an_empty_share_to_the_samba_user(share, monkeypatch, caplog):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    hand(share.folder)
    assert share.handed == [
        (share.folder, share.owner.st_uid + 1, share.owner.st_gid + 1)
    ]
    assert "uploads will fail" not in caplog.text


@pytest.mark.parametrize("euid, filled", [(1234, False), (0, True)])
def test_an_unwritable_share_is_otherwise_only_named(
    share, monkeypatch, caplog, euid, filled
):
    monkeypatch.setattr(os, "geteuid", lambda: euid)
    if filled:
        (share.folder / "upload").write_text("x")
    hand(share.folder)
    assert share.handed == []
    assert (
        f"sudo chown -R {share.owner.st_uid + 1}:{share.owner.st_gid + 1}"
        in caplog.text
    )


def test_a_share_that_samba_can_write_is_left_alone(share, monkeypatch, caplog):
    monkeypatch.setenv("SAMBA_USERID", str(share.owner.st_uid))
    hand(share.folder)
    assert share.handed == [] and caplog.text == ""


def test_docker_desktop_hosts_are_left_alone(share, monkeypatch, caplog):
    monkeypatch.setattr(start_orchestration._platform, "system", lambda: "Darwin")
    hand(share.folder)
    assert share.handed == [] and caplog.text == ""
