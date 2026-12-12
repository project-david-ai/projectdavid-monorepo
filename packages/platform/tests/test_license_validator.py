"""Regression coverage for Project David Platform licence enforcement."""

import base64
import builtins
import json
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from projectdavid_platform import license_validator, start_orchestration
from projectdavid_platform.license_validator import LicenseStatus, validate_license


def test_missing_cryptography_fails_closed(monkeypatch):
    """An unverifiable license must not be accepted as a valid license."""
    original_import = builtins.__import__

    def import_without_cryptography(name, *args, **kwargs):
        if name.startswith("cryptography"):
            raise ImportError("blocked for test")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_cryptography)

    result = license_validator.validate_license()

    assert result.status == license_validator.LicenseStatus.INVALID
    assert result.is_runnable is False
    assert "cryptography is required" in result.message


def test_runtime_license_is_enforced_for_normal_platform(monkeypatch):
    """Ordinary Platform startup must invoke the licence validator."""
    calls = []

    monkeypatch.setattr(
        start_orchestration,
        "_FIRST_PARTY_EMBEDDED_RUNTIME",
        False,
    )
    monkeypatch.setattr(
        start_orchestration,
        "_LICENSE_AVAILABLE",
        True,
    )
    monkeypatch.setattr(
        start_orchestration,
        "enforce_license",
        lambda: calls.append("enforced"),
    )

    assert start_orchestration._enforce_runtime_license() is True
    assert calls == ["enforced"]


def test_missing_validator_blocks_normal_platform(monkeypatch, caplog):
    """Ordinary Platform startup must fail closed if its validator disappears."""
    monkeypatch.setattr(
        start_orchestration,
        "_FIRST_PARTY_EMBEDDED_RUNTIME",
        False,
    )
    monkeypatch.setattr(
        start_orchestration,
        "_LICENSE_AVAILABLE",
        False,
    )
    monkeypatch.setattr(
        start_orchestration,
        "enforce_license",
        None,
    )

    assert start_orchestration._enforce_runtime_license() is False
    assert "licence validator is unavailable" in caplog.text.lower()


def test_first_party_embedded_runtime_skips_license(monkeypatch):
    """Q's deliberately frozen runtime may start without the commercial validator."""

    def unexpected_enforcement():
        raise AssertionError("Q embedded runtime must not invoke enforce_license")

    monkeypatch.setattr(
        start_orchestration,
        "_FIRST_PARTY_EMBEDDED_RUNTIME",
        True,
    )
    monkeypatch.setattr(
        start_orchestration,
        "_LICENSE_AVAILABLE",
        False,
    )
    monkeypatch.setattr(
        start_orchestration,
        "enforce_license",
        unexpected_enforcement,
    )

    assert start_orchestration._enforce_runtime_license() is True


def test_preflight_stops_before_docker_when_license_gate_fails(monkeypatch):
    """A failed licence gate must stop startup before Docker preflight work."""
    orchestrator = start_orchestration.Orchestrator.__new__(
        start_orchestration.Orchestrator
    )
    orchestrator.log = start_orchestration.log
    orchestrator.progress_json = False
    orchestrator.args = type(
        "Args",
        (),
        {
            "training": False,
            "vllm": False,
            "ollama": False,
        },
    )()

    docker_calls = []

    monkeypatch.setattr(
        start_orchestration,
        "_enforce_runtime_license",
        lambda: False,
    )
    monkeypatch.setattr(
        orchestrator,
        "_has_docker",
        lambda: docker_calls.append("docker") or True,
    )

    assert orchestrator._preflight() is False
    assert docker_calls == []


# ─── Trust anchor and grace period (nothing local extends either) ─────────────


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home and a working directory of their own, with no license in either."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PDAVID_LICENSE_PATH", raising=False)
    monkeypatch.delenv("PDAVID_PUBLIC_KEY_B64", raising=False)
    return home


def _public_b64(key):
    raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


def _signed_license(path, key, expires_at):
    payload = {
        "customer": "Example Ltd",
        "org_id": "org_example",
        "expires_at": expires_at,
    }
    canonical = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    signature = base64.b64encode(key.sign(canonical)).decode("ascii")
    path.write_text(json.dumps({"payload": payload, "signature": signature}))
    return str(path)


def _in_days(days):
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


def test_the_trust_anchor_is_not_replaced_by_the_environment(
    tmp_path, home, monkeypatch
):
    vendor = Ed25519PrivateKey.generate()
    attacker = Ed25519PrivateKey.generate()
    monkeypatch.setattr(license_validator, "_PDAVID_PUBLIC_KEY", _public_b64(vendor))
    monkeypatch.setenv("PDAVID_PUBLIC_KEY_B64", _public_b64(attacker))

    forged = validate_license(
        _signed_license(tmp_path / "a.lic", attacker, _in_days(90))
    )
    genuine = validate_license(
        _signed_license(tmp_path / "b.lic", vendor, _in_days(90))
    )

    assert forged.status == LicenseStatus.INVALID and forged.is_runnable is False
    assert genuine.status == LicenseStatus.VALID and genuine.is_runnable is True


def test_a_license_whose_expiry_has_no_time_zone_is_invalid(
    tmp_path, home, monkeypatch
):
    vendor = Ed25519PrivateKey.generate()
    monkeypatch.setattr(license_validator, "_PDAVID_PUBLIC_KEY", _public_b64(vendor))
    naive = (datetime.now(timezone.utc) + timedelta(days=90)).replace(tzinfo=None)

    result = validate_license(
        _signed_license(tmp_path / "naive.lic", vendor, naive.isoformat())
    )

    assert result.status == LicenseStatus.INVALID and result.is_runnable is False


def _marker(home):
    validate_license(str(home / "absent.lic"))  # the first run writes the marker
    return home / ".pdavid" / ".grace_start"


@pytest.mark.parametrize("days_ahead", [2, 3650])
def test_a_grace_marker_dated_in_the_future_gives_no_grace(home, days_ahead):
    _marker(home).write_text(_in_days(days_ahead))

    result = validate_license(str(home / "absent.lic"))

    assert result.status == LicenseStatus.MISSING and result.is_runnable is False


def test_a_clock_corrected_by_hours_keeps_the_grace_period(home):
    _marker(home).write_text(
        (datetime.now(timezone.utc) + timedelta(hours=14)).isoformat()
    )

    result = validate_license(str(home / "absent.lic"))

    assert result.status == LicenseStatus.GRACE and result.days_in_grace == 0


@pytest.mark.parametrize("content", [b"not a date", b"", b"\xff\xfe\x00"])
def test_a_grace_marker_that_cannot_be_read_gives_no_grace(home, content):
    _marker(home).write_bytes(content)

    result = validate_license(str(home / "absent.lic"))

    assert result.status == LicenseStatus.MISSING and result.is_runnable is False


def test_a_grace_marker_without_a_time_zone_gives_no_grace(home):
    naive = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    _marker(home).write_text(naive)

    result = validate_license(str(home / "absent.lic"))

    assert result.status == LicenseStatus.MISSING and result.is_runnable is False
