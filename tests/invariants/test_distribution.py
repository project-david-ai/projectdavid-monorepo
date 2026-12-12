"""Distribution and licensing context: the offline license validator.

Signing keys are generated at run time. The suite never reads or writes the real home
directory or working directory: both point at a temporary directory.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from projectdavid_platform import license_validator as licensing
from projectdavid_platform.license_validator import LicenseStatus, validate_license


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PDAVID_LICENSE_PATH", raising=False)
    monkeypatch.delenv("PDAVID_PUBLIC_KEY_B64", raising=False)
    return home


def _public_b64(private_key):
    raw = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


def _license(
    tmp_path,
    private_key,
    *,
    expires_in_days=90,
    expires_at=None,
    tamper=None,
    name="lic.json",
):
    payload = {
        "customer": "Example Ltd",
        "org_id": "org_example",
        "expires_at": expires_at
        or (datetime.now(timezone.utc) + timedelta(days=expires_in_days)).isoformat(),
    }
    canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    signature = base64.b64encode(private_key.sign(canonical)).decode("ascii")
    if tamper:
        payload.update(tamper)
    path = tmp_path / name
    path.write_text(json.dumps({"payload": payload, "signature": signature}))
    return str(path)


@pytest.fixture
def issuer(monkeypatch):
    """Stand in for the vendor key by patching the validator's trust-anchor accessor."""
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(licensing, "_get_public_key", lambda: _public_b64(key))
    return key


@pytest.fixture
def vendor(monkeypatch):
    """Stand in for the vendor key by replacing the pinned public key itself.

    ``issuer`` replaces the accessor. This one leaves ``_get_public_key`` in place, so the
    proofs of INV-DST-02 run the code that decides which key is trusted.
    """
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(licensing, "_PDAVID_PUBLIC_KEY", _public_b64(key))
    return key


@pytest.mark.invariant("INV-DST-01")
def test_only_a_license_signed_by_the_trust_anchor_and_unexpired_is_valid(
    tmp_path, issuer
):
    valid = validate_license(_license(tmp_path, issuer))
    assert valid.status == LicenseStatus.VALID and valid.is_runnable
    assert valid.org_id == "org_example" and 88 <= valid.days_remaining <= 90

    tampered = validate_license(
        _license(tmp_path, issuer, tamper={"org_id": "org_other"})
    )
    extended = validate_license(
        _license(tmp_path, issuer, tamper={"expires_at": "2999-01-01T00:00:00+00:00"})
    )
    foreign = validate_license(_license(tmp_path, Ed25519PrivateKey.generate()))
    expired = validate_license(_license(tmp_path, issuer, expires_in_days=-2))
    for result in (tampered, extended, foreign):
        assert result.status == LicenseStatus.INVALID and not result.is_runnable
    assert expired.status == LicenseStatus.EXPIRED and not expired.is_runnable

    malformed = tmp_path / "malformed.json"
    malformed.write_text("{not json")
    assert validate_license(str(malformed)).status == LicenseStatus.INVALID


@pytest.mark.invariant("INV-DST-01")
def test_without_a_license_the_grace_period_is_finite(tmp_path, isolated_home):
    first = validate_license(str(tmp_path / "absent.lic"))
    assert first.status == LicenseStatus.GRACE and first.is_runnable
    grace_file = isolated_home / ".pdavid" / ".grace_start"
    assert grace_file.exists()

    started = datetime.now(timezone.utc) - timedelta(
        days=licensing.GRACE_PERIOD_DAYS + 1
    )
    grace_file.write_text(started.isoformat())
    lapsed = validate_license(str(tmp_path / "absent.lic"))
    assert lapsed.status == LicenseStatus.MISSING and not lapsed.is_runnable


@pytest.mark.invariant("INV-DST-01")
def test_a_license_whose_expiry_has_no_time_zone_is_invalid(tmp_path, issuer):
    naive = (
        (datetime.now(timezone.utc) + timedelta(days=90))
        .replace(tzinfo=None)
        .isoformat()
    )

    result = validate_license(_license(tmp_path, issuer, expires_at=naive))

    assert result.status == LicenseStatus.INVALID and not result.is_runnable
    assert "expiry" in result.message


def _first_run(tmp_path, isolated_home):
    """Run once without a license, so that the CLI writes its grace marker; return it."""
    validate_license(str(tmp_path / "absent.lic"))
    marker = isolated_home / ".pdavid" / ".grace_start"
    assert marker.exists()
    return marker


@pytest.mark.invariant("INV-DST-02")
def test_runtime_configuration_cannot_replace_the_license_trust_anchor(
    tmp_path, monkeypatch, vendor
):
    attacker = Ed25519PrivateKey.generate()
    monkeypatch.setenv("PDAVID_PUBLIC_KEY_B64", _public_b64(attacker))

    forged = validate_license(
        _license(tmp_path, attacker, expires_in_days=3650, name="forged.json")
    )
    assert forged.status == LicenseStatus.INVALID and not forged.is_runnable

    genuine = validate_license(_license(tmp_path, vendor, name="genuine.json"))
    assert genuine.status == LicenseStatus.VALID and genuine.is_runnable
    assert licensing._get_public_key() == _public_b64(vendor)


@pytest.mark.invariant("INV-DST-02")
@pytest.mark.parametrize(
    "ahead", [timedelta(days=2), timedelta(days=3650)], ids=["two-days", "ten-years"]
)
def test_a_grace_marker_dated_in_the_future_is_no_grace(tmp_path, isolated_home, ahead):
    marker = _first_run(tmp_path, isolated_home)
    marker.write_text((datetime.now(timezone.utc) + ahead).isoformat())

    later = validate_license(str(tmp_path / "absent.lic"))

    assert later.status == LicenseStatus.MISSING and not later.is_runnable


@pytest.mark.invariant("INV-DST-02")
def test_a_clock_corrected_by_hours_does_not_end_the_grace_period(
    tmp_path, isolated_home
):
    marker = _first_run(tmp_path, isolated_home)
    # the widest offset between two time zones is 14 hours
    marker.write_text((datetime.now(timezone.utc) + timedelta(hours=14)).isoformat())

    later = validate_license(str(tmp_path / "absent.lic"))

    assert later.status == LicenseStatus.GRACE and later.is_runnable
    assert later.days_in_grace == 0, "a marker ahead of the clock has no negative age"
    assert f"{licensing.GRACE_PERIOD_DAYS} day(s) remaining" in later.message


@pytest.mark.invariant("INV-DST-02")
def test_a_grace_marker_in_the_past_counts_the_period_from_its_date(
    tmp_path, isolated_home
):
    marker = _first_run(tmp_path, isolated_home)
    marker.write_text((datetime.now(timezone.utc) - timedelta(days=10)).isoformat())

    later = validate_license(str(tmp_path / "absent.lic"))

    assert later.status == LicenseStatus.GRACE and later.days_in_grace == 10


@pytest.mark.invariant("INV-DST-02")
@pytest.mark.parametrize("kind", ["not-a-date", "empty", "not-text", "no-time-zone"])
def test_a_grace_marker_that_cannot_be_read_is_no_grace(tmp_path, isolated_home, kind):
    content = {
        "not-a-date": b"not a date",
        "empty": b"",
        "not-text": b"\xff\xfe\x00 not text",
        # the right time, written the way this module never writes it
        "no-time-zone": datetime.now(timezone.utc)
        .replace(tzinfo=None)
        .isoformat()
        .encode(),
    }[kind]
    marker = _first_run(tmp_path, isolated_home)
    marker.write_bytes(content)

    later = validate_license(str(tmp_path / "absent.lic"))

    assert later.status == LicenseStatus.MISSING and not later.is_runnable


@pytest.mark.invariant("INV-DST-02")
def test_a_grace_marker_that_is_not_a_file_is_no_grace(tmp_path, isolated_home):
    marker = _first_run(tmp_path, isolated_home)
    marker.unlink()
    marker.mkdir()

    later = validate_license(str(tmp_path / "absent.lic"))

    assert later.status == LicenseStatus.MISSING and not later.is_runnable
