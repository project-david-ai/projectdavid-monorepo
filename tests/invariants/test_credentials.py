"""Inference accounting context: provider keys and tenant-owned encrypted credentials.

Every key and secret here is generated at run time; none is written in the source.
"""

from __future__ import annotations

import importlib
import secrets

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from projectdavid_common import ValidationInterface
from projectdavid_orm.projectdavid_orm.models import Credential
from projectdavid_orm.projectdavid_orm.provider_keys import ProviderKey
from sqlalchemy import select
from src.api.entities_api.services.api_key_service import ApiKeyService
from src.api.entities_api.services.credential_service import (
    CredentialConfigurationError,
    CredentialResolutionError,
    CredentialService,
)
from src.api.entities_api.services.inference_usage_service import (
    AttemptReservation,
    InferenceUsageService,
    UsageConflict,
)
from src.api.entities_api.services.provider_key_service import (
    ProviderKeyConfigurationError,
    ProviderKeyNotFoundError,
    ProviderKeyService,
    ProviderKeyUnavailableError,
)

validator = ValidationInterface()


@pytest.fixture
def fernet_key():
    return Fernet.generate_key().decode("ascii")


@pytest.fixture
def credentials(session_factory, fernet_key):
    return CredentialService(
        session_factory=session_factory, key_provider=lambda: fernet_key
    )


@pytest.fixture
def provider_keys(session_factory, credentials):
    fingerprint_key = secrets.token_hex(32)
    return ProviderKeyService(
        session_factory=session_factory,
        credential_service=credentials,
        fingerprint_key_provider=lambda: fingerprint_key,
    )


def _secret() -> str:
    return "pk-" + secrets.token_urlsafe(24)


def _create(provider="openai", api_key=None, name=None):
    return validator.ProviderKeyCreate(
        provider=provider, api_key=api_key or _secret(), name=name
    )


@pytest.mark.invariant("INV-INF-04")
def test_provider_key_fingerprints_are_keyed_and_fail_closed(
    db, make, session_factory, credentials
):
    owner, other = make.user(), make.user()
    api_key = _secret()
    for missing in (
        None,
        "",
        "zz",
        secrets.token_hex(16),
    ):  # unset, not hex, wrong length
        service = ProviderKeyService(
            session_factory=session_factory,
            credential_service=credentials,
            fingerprint_key_provider=lambda value=missing: value,
        )
        with pytest.raises(ProviderKeyConfigurationError):
            service.register(_create(api_key=api_key), user_id=owner.id)
    assert db.query(ProviderKey).count() == 0 and db.query(Credential).count() == 0

    key = secrets.token_hex(32)
    service = ProviderKeyService(
        session_factory=session_factory,
        credential_service=credentials,
        fingerprint_key_provider=lambda: key,
    )
    first, created = service.register(_create(api_key=api_key), user_id=owner.id)
    again, created_again = service.register(_create(api_key=api_key), user_id=owner.id)
    theirs, _ = service.register(_create(api_key=api_key), user_id=other.id)
    assert created and not created_again and again.id == first.id
    fingerprints = dict(
        db.execute(select(ProviderKey.id, ProviderKey.fingerprint)).all()
    )
    assert fingerprints[first.id] != fingerprints[theirs.id]  # bound to the owner
    assert api_key not in fingerprints[first.id]
    assert len(fingerprints[first.id]) == 64


@pytest.mark.invariant("INV-INF-05")
def test_provider_keys_are_owner_scoped_and_revocation_is_permanent(
    db, make, provider_keys
):
    owner, stranger = make.user(), make.user()
    api_key = _secret()
    registered, _ = provider_keys.register(
        _create(api_key=api_key, name="main"), user_id=owner.id
    )
    rename = validator.ProviderKeyUpdate(name="renamed")

    for call in (
        lambda: provider_keys.get_key(
            provider_key_id=registered.id, user_id=stranger.id
        ),
        lambda: provider_keys.update_key(
            provider_key_id=registered.id, user_id=stranger.id, update=rename
        ),
        lambda: provider_keys.revoke(
            provider_key_id=registered.id, user_id=stranger.id
        ),
        lambda: provider_keys.resolve_for_inference(
            provider_key_id=registered.id, user_id=stranger.id, provider="openai"
        ),
    ):
        with pytest.raises(ProviderKeyNotFoundError):
            call()
    assert provider_keys.list_keys(user_id=stranger.id) == []

    provider_keys.revoke(provider_key_id=registered.id, user_id=owner.id)
    provider_keys.revoke(provider_key_id=registered.id, user_id=owner.id)  # idempotent
    db.expire_all()
    row = db.get(ProviderKey, registered.id)
    credential = db.get(Credential, row.credential_id)
    assert row.revoked_at is not None and row.fingerprint is None
    assert credential.encrypted_payload == "revoked"  # ciphertext retired
    with pytest.raises(ProviderKeyUnavailableError):
        provider_keys.resolve_for_inference(
            provider_key_id=registered.id, user_id=owner.id, provider="openai"
        )
    renewed, created = provider_keys.register(
        _create(api_key=api_key), user_id=owner.id
    )
    assert created and renewed.id != registered.id  # the revoked key never comes back


@pytest.mark.invariant("INV-INF-06")
def test_credentials_are_encrypted_at_rest_and_resolved_only_for_their_owner(
    db, make, session_factory, credentials
):
    owner, stranger = make.user(), make.user()
    secret = _secret()
    reference = credentials.create(
        user_id=owner.id, kind="mcp_bearer", payload={"token": secret}
    )

    stored = db.get(Credential, reference.id)
    assert secret not in stored.encrypted_payload and stored.encryption_version == 1
    assert credentials.resolve(credential_id=reference.id, user_id=owner.id) == {
        "token": secret
    }

    with pytest.raises(CredentialResolutionError):  # another tenant
        credentials.resolve(credential_id=reference.id, user_id=stranger.id)
    with pytest.raises(CredentialResolutionError):  # another purpose
        credentials.resolve(
            credential_id=reference.id,
            user_id=owner.id,
            expected_kind="inference_provider",
        )
    other_key = Fernet.generate_key().decode("ascii")
    rotated = CredentialService(
        session_factory=session_factory, key_provider=lambda: other_key
    )
    with pytest.raises(CredentialResolutionError):  # wrong key never yields plaintext
        rotated.resolve(credential_id=reference.id, user_id=owner.id)
    stored.encrypted_payload = stored.encrypted_payload[:-4] + "AAAA"
    db.commit()
    with pytest.raises(CredentialResolutionError):  # tampered ciphertext
        credentials.resolve(credential_id=reference.id, user_id=owner.id)


@pytest.mark.invariant("INV-INF-06")
@pytest.mark.parametrize("configured", [None, "", "   ", "not-a-fernet-key"])
def test_credential_encryption_fails_closed_without_a_valid_key(
    db, make, session_factory, configured
):
    owner = make.user()
    service = CredentialService(
        session_factory=session_factory, key_provider=lambda: configured
    )
    with pytest.raises(CredentialConfigurationError):
        service.create(
            user_id=owner.id, kind="mcp_bearer", payload={"token": _secret()}
        )
    assert db.query(Credential).count() == 0


@pytest.mark.invariant("INV-INF-07")
def test_provider_secrets_never_leave_through_read_models(db, make, provider_keys):
    owner = make.user()
    api_key = _secret()
    request = _create(api_key=api_key, name="main")
    assert api_key not in request.model_dump_json() and api_key not in repr(request)
    registered, _ = provider_keys.register(request, user_id=owner.id)
    listed = provider_keys.list_keys(user_id=owner.id)
    for read in (registered, *listed):
        assert api_key not in read.model_dump_json()
    assert not {"api_key", "fingerprint", "credential_id"} & set(
        validator.ProviderKeyRead.model_fields
    )


@pytest.mark.invariant("PI-09")
def test_a_provider_secret_is_released_only_for_an_active_matching_key(
    db, make, provider_keys
):
    owner = make.user()
    api_key = _secret()
    registered, _ = provider_keys.register(_create(api_key=api_key), user_id=owner.id)

    assert (
        provider_keys.resolve_for_inference(
            provider_key_id=registered.id, user_id=owner.id, provider="openai"
        )
        == api_key
    )
    with pytest.raises(ProviderKeyUnavailableError):
        provider_keys.resolve_for_inference(
            provider_key_id=registered.id, user_id=owner.id, provider="anthropic"
        )

    usage = InferenceUsageService()

    def reserve(attempt_id, provider="openai"):
        return usage.reserve_attempt(
            db,
            identity=AttemptReservation(
                attempt_id=attempt_id,
                owner_user_id=owner.id,
                provider=provider,
                requested_model="m",
                upstream_model="m",
                provider_key_id=registered.id,
            ),
        )

    with pytest.raises(UsageConflict):  # the key belongs to another provider
        reserve("attempt_mismatch", provider="anthropic")
    assert reserve("attempt_ok").provider_key_id == registered.id
    db.commit()
    provider_keys.revoke(provider_key_id=registered.id, user_id=owner.id)
    with pytest.raises(ProviderKeyUnavailableError):  # a revoked key releases nothing
        provider_keys.resolve_for_inference(
            provider_key_id=registered.id, user_id=owner.id, provider="openai"
        )
    with pytest.raises(UsageConflict):  # revoked keys admit no new dispatch
        reserve("attempt_after_revoke")
    db.rollback()
    with pytest.raises(UsageConflict):  # nor a claim of an earlier reservation
        usage.claim_attempt(db, owner_user_id=owner.id, attempt_id="attempt_ok")


@pytest.mark.invariant("INV-INF-07")
def test_a_request_that_is_refused_as_invalid_gets_none_of_its_values_back(db, make):
    """FastAPI's own 422 repeats the input that it refused; Core's names the place and why."""
    key = ApiKeyService(db).create_key(make.user().id)[0]
    app = importlib.import_module("src.api.entities_api.app").create_app(init_db=False)
    client = TestClient(app, raise_server_exceptions=False)
    secret = _secret()

    def post(path, **body):
        return client.post(path, headers={"X-API-Key": key}, **body)

    refused = [
        # the secret under a wrong name
        post("/v1/provider-keys", json={"provider": "openai", "apikey": secret}),
        # a body without its model, the provider key with it
        post("/v1/completions", json={"api_key": secret, "thread_id": "t"}),
        # a value of the wrong type
        post("/v1/provider-keys", json={"provider": "openai", "api_key": [secret]}),
        # a body that is no JSON
        post("/v1/provider-keys", content='{"api_key": "' + secret + '"'),
    ]
    for response in refused:
        assert response.status_code == 422, response.text
        assert secret not in response.text
        errors = response.json()["detail"]
        assert errors and all(set(error) == {"type", "loc", "msg"} for error in errors)
    # where and why are still told
    assert refused[0].json()["detail"][0]["loc"] == ["body", "api_key"]
    assert refused[0].json()["detail"][0]["type"] == "missing"
