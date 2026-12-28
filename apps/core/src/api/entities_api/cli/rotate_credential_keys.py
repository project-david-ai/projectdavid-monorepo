"""Controlled rotation and verification for Core credential and HMAC keys.

Reuses ``CredentialService`` and ``ProviderKeyService`` directly so there is no
duplicated cryptography or ownership logic. Never logs keys, ciphertexts,
plaintexts, or raw fingerprints — only counts, identifiers, and exception class
names.

Usage:
    python -m src.api.entities_api.cli.rotate_credential_keys --dry-run
    python -m src.api.entities_api.cli.rotate_credential_keys --apply
    python -m src.api.entities_api.cli.rotate_credential_keys --verify-only
"""

from __future__ import annotations

import argparse
import hmac
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from projectdavid_orm import ProviderKey
from projectdavid_orm.projectdavid_orm.models import Credential

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.services.credential_service import (
    CredentialResolutionError,
    CredentialService,
)
from src.api.entities_api.services.erasure_state import lock_user
from src.api.entities_api.services.provider_key_service import ProviderKeyService

LOG = logging.getLogger(__name__)


@dataclass
class RotationReport:
    """Sanitised summary of a rotation or verification pass."""

    mode: str
    credentials_already_active: int = 0
    credentials_rotated: int = 0
    credentials_needing_rotation: int = 0
    credentials_skipped_revoked: int = 0
    credentials_failed: list[str] = field(default_factory=list)
    fingerprints_already_active: int = 0
    fingerprints_rotated: int = 0
    fingerprints_needing_rotation: int = 0
    fingerprints_collisions: list[str] = field(default_factory=list)
    fingerprints_failed: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        if (
            self.credentials_failed
            or self.fingerprints_collisions
            or self.fingerprints_failed
        ):
            return False
        if self.mode == "verify":
            return (
                self.credentials_needing_rotation == 0
                and self.fingerprints_needing_rotation == 0
            )
        return True


def _validate_configuration(
    credential_service: CredentialService,
    provider_key_service: ProviderKeyService,
) -> None:
    """Fail closed before touching any row if active or previous keys are invalid."""
    credential_service._decrypt_cipher()
    provider_key_service._fingerprint_secret()
    provider_key_service._previous_fingerprint_secrets()


def _rotate_credentials(
    *,
    session_factory: Callable[[], Any],
    credential_service: CredentialService,
    mode: str,
    report: RotationReport,
) -> None:
    with session_factory() as db:
        ids = [
            row[0]
            for row in (
                db.query(Credential.id)
                .filter(Credential.encrypted_payload != "revoked")
                .order_by(Credential.id)
                .all()
            )
        ]

    for cred_id in ids:
        with session_factory() as db:
            row = (
                db.query(Credential)
                .filter(Credential.id == cred_id)
                .with_for_update()
                .first()
            )
            if row is None or row.encrypted_payload == "revoked":
                report.credentials_skipped_revoked += 1
                continue
            if row.encryption_version != credential_service.ENCRYPTION_VERSION:
                report.credentials_failed.append(cred_id)
                LOG.error(
                    "Credential rotation failed for id=%s (unsupported_version).",
                    cred_id,
                )
                continue

            ciphertext = row.encrypted_payload
            try:
                credential_service.decrypt_payload(ciphertext, allow_previous=False)
                report.credentials_already_active += 1
                continue
            except CredentialResolutionError:
                pass

            try:
                payload = credential_service.decrypt_payload(
                    ciphertext, allow_previous=True
                )
            except CredentialResolutionError as exc:
                report.credentials_failed.append(cred_id)
                LOG.error(
                    "Credential decryption failed for id=%s (%s).",
                    cred_id,
                    type(exc).__name__,
                )
                continue

            if mode == "verify":
                report.credentials_needing_rotation += 1
                continue

            try:
                new_ciphertext = credential_service._encrypt_payload(payload)
                verified = credential_service.decrypt_payload(
                    new_ciphertext, allow_previous=False
                )
                if verified != payload:
                    raise CredentialResolutionError("Round-trip mismatch")
                if mode == "apply":
                    row.encrypted_payload = new_ciphertext
                    db.commit()
                    report.credentials_rotated += 1
                else:
                    db.rollback()
                    report.credentials_needing_rotation += 1
            except Exception as exc:
                db.rollback()
                report.credentials_failed.append(cred_id)
                LOG.error(
                    "Credential re-encryption failed for id=%s (%s).",
                    cred_id,
                    type(exc).__name__,
                )


def _rotate_fingerprints(
    *,
    session_factory: Callable[[], Any],
    credential_service: CredentialService,
    provider_key_service: ProviderKeyService,
    mode: str,
    report: RotationReport,
) -> None:
    with session_factory() as db:
        targets = [
            (row[0], row[1])
            for row in (
                db.query(ProviderKey.id, ProviderKey.owner_id)
                .filter(ProviderKey.revoked_at.is_(None))
                .order_by(ProviderKey.owner_id, ProviderKey.id)
                .all()
            )
        ]

    for provider_key_id, owner_id in targets:
        with session_factory() as db:
            # Match ProviderKeyService.revoke() lock order (owner first) to avoid deadlocks.
            lock_user(db, owner_id)
            row = (
                db.query(ProviderKey)
                .filter(
                    ProviderKey.id == provider_key_id,
                    ProviderKey.owner_id == owner_id,
                )
                .with_for_update()
                .first()
            )
            if row is None or row.revoked_at is not None:
                continue

            try:
                payload = credential_service.resolve_in_session(
                    db=db,
                    credential_id=row.credential_id,
                    user_id=owner_id,
                    expected_kind=provider_key_service.CREDENTIAL_KIND,
                )
                api_key = payload.get("api_key")
                if not isinstance(api_key, str) or not api_key:
                    raise CredentialResolutionError("Missing api_key field")
                expected_fp = provider_key_service._fingerprint(
                    user_id=owner_id,
                    provider=row.provider,
                    api_key=api_key,
                )
            except Exception as exc:
                db.rollback()
                report.fingerprints_failed.append(provider_key_id)
                LOG.error(
                    "Fingerprint recomputation failed for id=%s (%s).",
                    provider_key_id,
                    type(exc).__name__,
                )
                continue

            if hmac.compare_digest(row.fingerprint or "", expected_fp):
                report.fingerprints_already_active += 1
                continue

            if mode == "verify":
                report.fingerprints_needing_rotation += 1
                continue

            collision = (
                db.query(ProviderKey.id)
                .filter(
                    ProviderKey.owner_id == owner_id,
                    ProviderKey.provider == row.provider,
                    ProviderKey.fingerprint == expected_fp,
                    ProviderKey.revoked_at.is_(None),
                    ProviderKey.id != row.id,
                )
                .first()
            )
            if collision is not None:
                db.rollback()
                report.fingerprints_collisions.append(provider_key_id)
                LOG.error(
                    "Fingerprint collision detected for id=%s owner_id=%s.",
                    provider_key_id,
                    owner_id,
                )
                continue

            if mode == "apply":
                try:
                    row.fingerprint = expected_fp
                    db.commit()
                    report.fingerprints_rotated += 1
                except Exception as exc:
                    db.rollback()
                    report.fingerprints_failed.append(provider_key_id)
                    LOG.error(
                        "Fingerprint update failed for id=%s (%s).",
                        provider_key_id,
                        type(exc).__name__,
                    )
            else:
                db.rollback()
                report.fingerprints_needing_rotation += 1


def rotate_keys(
    *,
    mode: str = "dry-run",
    session_factory: Callable[[], Any] = SessionLocal,
    credential_service: CredentialService | None = None,
    provider_key_service: ProviderKeyService | None = None,
) -> RotationReport:
    """Execute a dry-run, apply, or verify-only rotation pass."""
    if mode not in ("dry-run", "apply", "verify"):
        raise ValueError("mode must be one of: dry-run, apply, verify")

    cred_svc = credential_service or CredentialService(session_factory=session_factory)
    pkey_svc = provider_key_service or ProviderKeyService(
        session_factory=session_factory,
        credential_service=cred_svc,
    )
    _validate_configuration(cred_svc, pkey_svc)

    report = RotationReport(mode=mode)
    _rotate_credentials(
        session_factory=session_factory,
        credential_service=cred_svc,
        mode=mode,
        report=report,
    )
    _rotate_fingerprints(
        session_factory=session_factory,
        credential_service=cred_svc,
        provider_key_service=pkey_svc,
        mode=mode,
        report=report,
    )
    return report


def _format_report(report: RotationReport) -> str:
    return (
        f"mode={report.mode} "
        f"credentials_already_active={report.credentials_already_active} "
        f"credentials_rotated={report.credentials_rotated} "
        f"credentials_needing_rotation={report.credentials_needing_rotation} "
        f"credentials_skipped_revoked={report.credentials_skipped_revoked} "
        f"credentials_failed={len(report.credentials_failed)} "
        f"fingerprints_already_active={report.fingerprints_already_active} "
        f"fingerprints_rotated={report.fingerprints_rotated} "
        f"fingerprints_needing_rotation={report.fingerprints_needing_rotation} "
        f"fingerprints_collisions={len(report.fingerprints_collisions)} "
        f"fingerprints_failed={len(report.fingerprints_failed)}"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rotate or verify Core credential encryption and HMAC keys."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be rotated without modifying the database (default).",
    )
    group.add_argument(
        "--apply",
        action="store_true",
        help="Re-encrypt active credentials and recompute active provider-key fingerprints.",
    )
    group.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify all active rows use the current active keys alone.",
    )
    args = parser.parse_args(argv)
    mode = "apply" if args.apply else "verify" if args.verify_only else "dry-run"

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    report = rotate_keys(mode=mode)
    print(_format_report(report))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
