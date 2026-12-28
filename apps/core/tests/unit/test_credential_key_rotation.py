"""Unit tests for dual-key validation and rotation helpers (no DB required)."""

from __future__ import annotations

import secrets

import pytest
from cryptography.fernet import Fernet

from src.api.entities_api.services.credential_service import (
    CredentialConfigurationError,
    CredentialResolutionError,
    CredentialService,
)
from src.api.entities_api.services.provider_key_service import (
    ProviderKeyConfigurationError,
    ProviderKeyService,
)


def _fernet() -> str:
    return Fernet.generate_key().decode("ascii")


def test_credential_service_encrypts_with_active_and_decrypts_previous() -> None:
    old_key = _fernet()
    new_key = _fernet()
    payload = {"api_key": "sk-synthetic-unit-0001"}

    old_svc = CredentialService(
        key_provider=lambda: old_key,
        previous_keys_provider=lambda: None,
    )
    old_ct = old_svc._encrypt_payload(payload)

    rotating_svc = CredentialService(
        key_provider=lambda: new_key,
        previous_keys_provider=lambda: f" , {old_key} , ",
    )
    assert rotating_svc.decrypt_payload(old_ct, allow_previous=True) == payload
    with pytest.raises(CredentialResolutionError):
        rotating_svc.decrypt_payload(old_ct, allow_previous=False)

    new_ct = rotating_svc._encrypt_payload(payload)
    new_only_svc = CredentialService(
        key_provider=lambda: new_key,
        previous_keys_provider=lambda: None,
    )
    assert new_only_svc.decrypt_payload(new_ct, allow_previous=False) == payload
    with pytest.raises(CredentialResolutionError):
        old_svc.decrypt_payload(new_ct, allow_previous=True)


def test_credential_service_rejects_malformed_previous_key_without_leaking() -> None:
    bad_value = "not-a-real-fernet-key-synthetic-secret"
    svc = CredentialService(
        key_provider=_fernet,
        previous_keys_provider=lambda: bad_value,
    )
    with pytest.raises(CredentialConfigurationError) as exc_info:
        svc._decrypt_cipher()
    assert bad_value not in str(exc_info.value)
    assert CredentialService.PREVIOUS_ENV_KEY in str(exc_info.value)


def test_provider_key_service_candidate_fingerprints_and_validation() -> None:
    old_hmac = secrets.token_hex(32)
    new_hmac = secrets.token_hex(32)
    svc = ProviderKeyService(
        fingerprint_key_provider=lambda: new_hmac,
        previous_fingerprint_keys_provider=lambda: f" {old_hmac} , {new_hmac} ",
    )
    candidates = svc._candidate_fingerprints(
        user_id="user_a",
        provider="openai",
        api_key="sk-synthetic-unit-0002",
    )
    assert len(candidates) == 2
    assert candidates[0] == svc._fingerprint(
        user_id="user_a",
        provider="openai",
        api_key="sk-synthetic-unit-0002",
    )
    old_svc = ProviderKeyService(
        fingerprint_key_provider=lambda: old_hmac,
        previous_fingerprint_keys_provider=lambda: None,
    )
    assert candidates[1] == old_svc._fingerprint(
        user_id="user_a",
        provider="openai",
        api_key="sk-synthetic-unit-0002",
    )

    bad_hmac = "zz-not-hex-synthetic-secret"
    bad_svc = ProviderKeyService(
        fingerprint_key_provider=lambda: new_hmac,
        previous_fingerprint_keys_provider=lambda: bad_hmac,
    )
    with pytest.raises(ProviderKeyConfigurationError) as exc_info:
        bad_svc._previous_fingerprint_secrets()
    assert bad_hmac not in str(exc_info.value)

    short_hmac = "ab" * 16
    short_svc = ProviderKeyService(
        fingerprint_key_provider=lambda: new_hmac,
        previous_fingerprint_keys_provider=lambda: short_hmac,
    )
    with pytest.raises(ProviderKeyConfigurationError) as exc_info:
        short_svc._previous_fingerprint_secrets()
    assert short_hmac not in str(exc_info.value)
