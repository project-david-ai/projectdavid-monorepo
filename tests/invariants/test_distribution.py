"""Distribution and licensing context: the offline license validator and the runtime that
the platform package generates.

Signing keys are generated at run time. The suite never reads or writes the real home
directory or working directory: both point at a temporary directory.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import stat
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from dotenv import dotenv_values
from projectdavid_platform import license_validator as licensing
from projectdavid_platform import start_orchestration
from projectdavid_platform.license_validator import LicenseStatus, validate_license
from projectdavid_platform.start_orchestration import Orchestrator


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


# ── The generated runtime (INV-DST-04) ───────────────────────────────────────────────

#: The port that each service of the stack listens on, by the names that reach it.
LISTENS = {
    "api": 9000,
    "browser": 3000,
    "db": 3306,
    "inference_worker": 8000,
    "ingestion-worker": 9011,
    "ollama": 11434,
    "otel-collector": 4317,
    "qdrant": 6333,
    "redis": 6379,
    "sandbox": 8000,
    "searxng": 8080,
    "vllm_server": 8000,
}
DEFAULT_PORTS = {"http": 80, "https": 443, "ws": 80, "wss": 443}


def interpolated(value: str, settings: dict) -> str:
    """A compose value with its ``${NAME}``, ``${NAME:-default}`` and ``${NAME:?why}``."""

    def put(match):
        name, operator, word = match.group(1), match.group(2) or "", match.group(3) or ""
        current = settings.get(name) or ""
        return current or (word if operator.endswith("-") else "")

    return re.sub(r"\$\{(\w+)(?:(:?[-?])([^}]*))?\}", put, value)


def assert_address_works(name: str, value: str, where: str) -> None:
    parts = urlsplit(value)
    assert parts.scheme and parts.hostname and not re.search(r"\s", value), (
        where,
        value,
    )
    port = parts.port or DEFAULT_PORTS.get(parts.scheme)  # raises on a bad port
    if parts.hostname in LISTENS:
        assert port == LISTENS[parts.hostname], (where, value)
    if name == "ASSISTANTS_BASE_URL":  # Core's address of the API it serves
        assert parts.netloc == "api:9000", (where, value)


def address_settings(settings: dict):
    for name, value in settings.items():
        if name.endswith(("_URL", "_ENDPOINT")) and value:
            yield name, value


def stack_services(code_root):
    package = code_root / "packages/platform/projectdavid_platform"
    for name in ("docker-compose.yml", "docker-compose.ollama.yml"):
        document = yaml.safe_load((package / name).read_text(encoding="utf-8"))
        for service, definition in document["services"].items():
            values = definition.get("environment") or []
            if isinstance(values, dict):
                values = [f"{key}={value}" for key, value in values.items()]
            yield f"{name}: {service}", dict(str(v).partition("=")[::2] for v in values)


@pytest.mark.invariant("INV-DST-04")
def test_every_address_in_a_generated_runtime_works(tmp_path, code_root):
    instance = Orchestrator.__new__(Orchestrator)
    instance.log = logging.getLogger(__name__)
    instance.managed_runtime = True  # asks the operator nothing
    instance.compose_config = None
    instance._generate_dot_env_file()
    generated = dict(dotenv_values(tmp_path / ".env"))

    checked = 0
    for name, value in address_settings(generated):
        assert_address_works(name, value, ".env")
        checked += 1
    # what the services are handed, with the generated values and with none of them
    for where, settings in stack_services(code_root):
        for values in (generated, {}):
            resolved = {k: interpolated(v, values) for k, v in settings.items()}
            for name, value in address_settings(resolved):
                assert_address_works(name, value, where)
                checked += 1
    assert checked > 20, checked


@pytest.mark.invariant("INV-DST-04")
def test_an_upgrade_repairs_an_address_that_an_earlier_release_wrote(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# Auto-generated by projectdavid-platform — test\n"
        "ASSISTANTS_BASE_URL=http: // nginx_proxy: 80\n",
        encoding="utf-8",
    )
    instance = Orchestrator.__new__(Orchestrator)
    instance.log = logging.getLogger(__name__)

    instance._migrate_generated_env_defaults(env)

    assert_address_works(
        "ASSISTANTS_BASE_URL", dotenv_values(env)["ASSISTANTS_BASE_URL"], ".env"
    )


@pytest.fixture
def common_umask():
    """The umask of most hosts: a file that asks for no mode is readable by everyone."""
    before = os.umask(0o022)
    yield
    os.umask(before)


def _mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _orchestrator():
    instance = Orchestrator.__new__(Orchestrator)
    instance.log = logging.getLogger(__name__)
    instance.managed_runtime = True  # asks the operator nothing
    instance.compose_config = None
    return instance


def _secrets(generated: dict) -> list[str]:
    """Every value of a generated ``.env`` that lets its holder in: each generated secret and
    every password that stands inside a URL."""
    values = [generated[name] for name in Orchestrator._GENERATED_SECRETS if generated.get(name)]
    values += [urlsplit(v).password for v in generated.values() if v and "://" in v]
    return [value for value in values if value]


@pytest.mark.invariant("INV-DST-03")
def test_the_first_run_writes_env_for_its_owner_and_prints_no_secret(
    tmp_path, common_umask, capsys, caplog
):
    caplog.set_level(logging.DEBUG)

    _orchestrator()._generate_dot_env_file()

    env = tmp_path / ".env"
    assert _mode(env) == 0o600
    secrets = _secrets(dict(dotenv_values(env)))
    assert len(secrets) >= 8, secrets
    said = "".join(capsys.readouterr()) + caplog.text
    assert "DATABASE_URL" in said, "the summary is gone"
    assert [value for value in secrets if value in said] == []


@pytest.mark.invariant("INV-DST-03")
def test_an_env_that_an_earlier_release_wrote_is_made_its_owners(
    tmp_path, common_umask, monkeypatch, caplog
):
    monkeypatch.setattr(start_orchestration, "load_dotenv", lambda **kwargs: None)
    generated = tmp_path / ".env"
    _orchestrator()._generate_dot_env_file()
    generated.chmod(0o644)  # as an earlier release left it: nothing else needs a change
    before = generated.read_text(encoding="utf-8")

    _orchestrator()._check_for_required_env_file()

    assert _mode(generated) == 0o600
    assert generated.read_text(encoding="utf-8") == before
    # An operator's own file is not touched; it is named.
    own = tmp_path / ".env"
    own.write_text("HF_TOKEN=hf_x\n", encoding="utf-8")
    own.chmod(0o640)
    caplog.clear()
    start_orchestration.restrict_env_file(own)
    assert _mode(own) == 0o640 and "chmod 600" in caplog.text


@pytest.mark.invariant("INV-DST-03")
def test_configure_leaves_env_for_its_owner(tmp_path, common_umask, monkeypatch):
    monkeypatch.setattr(start_orchestration, "load_dotenv", lambda **kwargs: None)
    env = tmp_path / ".env"
    env.write_text(
        f"{start_orchestration._GENERATED_ENV_HEADER} — test\nHF_TOKEN=\n",
        encoding="utf-8",
    )

    start_orchestration.configure(set_var=["HF_TOKEN=hf_y"], interactive=False)

    assert _mode(env) == 0o600 and dotenv_values(env)["HF_TOKEN"] == "hf_y"


# --- INV-DST-05: a runtime on Linux can store files ---------------------------------------------


@pytest.mark.invariant("INV-DST-05")
@pytest.mark.skipif(not hasattr(os, "chown"), reason="POSIX ownership")
def test_the_share_that_samba_writes_is_handed_to_its_user_or_named(tmp_path, monkeypatch, caplog):
    share = tmp_path / "shared_data"
    share.mkdir(mode=0o755)
    owner = share.stat()
    handed = []
    monkeypatch.setattr(start_orchestration._platform, "system", lambda: "Linux")
    monkeypatch.setattr(os, "chown", lambda *args: handed.append(args))
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("SAMBA_USERID", str(owner.st_uid + 1))
    monkeypatch.setenv("SAMBA_GROUPID", str(owner.st_gid + 1))
    instance = Orchestrator.__new__(Orchestrator)
    instance.log = logging.getLogger(__name__)

    # empty and ours to give: the Samba user gets it
    instance._hand_share_to_samba(share)
    assert handed == [(share, owner.st_uid + 1, owner.st_gid + 1)]
    assert "uploads will fail" not in caplog.text

    # holding files, it is left as it is, and the command that fixes it is named
    (share / "upload").write_text("x")
    instance._hand_share_to_samba(share)
    assert len(handed) == 1
    assert f"sudo chown -R {owner.st_uid + 1}:{owner.st_gid + 1}" in caplog.text
