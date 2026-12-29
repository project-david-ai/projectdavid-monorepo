"""An owner's network credentials for coding sessions (spec 016 tasks T047; contracts/network-
credentials.md).

An owner stores a secret for one exact host, once, with their own key; a Run whose snapshot names
that host in ``credentials`` gets it added to the requests that its session makes to that host,
by the egress proxy, after each request has left the session. The session, the sandbox service and
the model never hold it. This module is Core's side: it stores the secret encrypted (the
credentials table, kind ``network``, one row for an owner and a host, found by its derived id),
shows its owner what it is without its value, reads the rows that a session's admission names and
tells the proxy to forget one when it goes (INV-COD-29).
"""

from __future__ import annotations

import hashlib
import logging
import threading
from datetime import timezone
from typing import Any, Iterable, Mapping, Optional

from projectdavid_orm.projectdavid_orm.models import Credential
from sqlalchemy import func

from src.api.entities_api.db.database import SessionLocal
from src.api.entities_api.egress import credentials as wire_rules
from src.api.entities_api.egress import policy as egress_policy
from src.api.entities_api.outbound.hosts import exact_name
from src.api.entities_api.services import coding_egress, coding_revocations
from src.api.entities_api.services.credential_service import (
    CredentialConfigurationError,
    CredentialResolutionError,
    CredentialService,
)
from src.api.entities_api.services.erasure_state import require_mutable_user

log = logging.getLogger(__name__)

#: The credentials table's kind of these rows, and the prefix of their derived ids.
KIND = "network"
ID_PREFIX = "ncr_"

TEXT_OFF = egress_policy.TEXT_CREDENTIALS_OFF
TEXT_MISSING = "Network credential not found"
TEXT_HOST = "The host is not a valid host name or is not allowed."
TEXT_FIELDS = "The network credential is not valid."
TEXT_LIMIT = "Too many network credentials."
TEXT_UNAVAILABLE = "Network credentials are not available."


class CredentialFailure(Exception):
    """A refusal or a failure of a credential route, with its status and fixed text."""

    def __init__(self, status_code: int, text: str):
        super().__init__(text)
        self.status_code = status_code
        self.text = text


def credential_id(owner_id: str, host: str) -> str:
    """The row of an owner's credential for a host: found by this id, so that there is at most
    one for the pair and no lookup reads a ciphertext."""
    digest = hashlib.sha256(f"{owner_id}\0{host}".encode("utf-8")).hexdigest()
    return ID_PREFIX + digest[:40]


def require_enabled(owner_id: Any) -> egress_policy.EgressConfig:
    """The settings, when the operator allows credentials and the owner may use network; else
    the fixed 403."""
    config = egress_policy.egress_config()
    if config.credentials <= 0 or not egress_policy.owner_permitted(config, owner_id):
        raise CredentialFailure(403, TEXT_OFF)
    return config


def _payload(
    host: str,
    kind: str,
    username: Optional[str],
    header: Optional[str],
    value: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"host": host, "kind": kind, "value": value}
    if username is not None:
        payload["username"] = username
    if header is not None:
        payload["header"] = header
    return payload


def _stamp(moment: Any) -> str:
    if moment is None:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _view(row: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    """What an owner sees of a credential: never its value."""
    answer: dict[str, Any] = {"host": payload.get("host"), "kind": payload.get("kind")}
    if payload.get("username") is not None:
        answer["username"] = payload["username"]
    if payload.get("header") is not None:
        answer["header"] = payload["header"]
    answer["created_at"] = _stamp(row.created_at)
    answer["updated_at"] = _stamp(row.updated_at)
    return answer


def _service() -> CredentialService:
    return CredentialService(session_factory=SessionLocal)


def stored_count(db: Any, owner_id: str) -> int:
    """How many network credentials the owner holds: counted from the rows, never read or
    decrypted. The limit of ``put`` and the capabilities answer's ``used`` are this one count.
    """
    return int(
        db.query(func.count(Credential.id))
        .filter(Credential.owner_id == owner_id, Credential.kind == KIND)
        .scalar()
        or 0
    )


def put(
    db: Any,
    owner_id: str,
    host: str,
    *,
    kind: Any,
    username: Any = None,
    header: Any = None,
    value: Any,
) -> tuple[dict[str, Any], bool]:
    """Store the owner's credential for ``host``, replacing the one that is there: the answer
    without its value, and whether it is new. A replaced credential goes from the sessions that
    hold it at once, and the next call of their Runs hands the proxy the new one."""
    config = require_enabled(owner_id)
    if not exact_name(host) or host in config.denied_hosts:
        raise CredentialFailure(422, TEXT_HOST)
    if not wire_rules.fields_valid(kind, username, header, value):
        raise CredentialFailure(422, TEXT_FIELDS)
    payload = _payload(host, kind, username, header, value)
    service = _service()
    identifier = credential_id(owner_id, host)
    try:
        # The owner's row is locked, and an account that is being erased is refused: the count
        # below and the write are one step, and no credential outlives the erasure.
        require_mutable_user(db, owner_id)
        row = (
            db.query(Credential)
            .filter(Credential.id == identifier, Credential.owner_id == owner_id)
            .with_for_update()
            .first()
        )
        created = row is None
        revocation_id: Optional[str] = None
        if row is None:
            if stored_count(db, owner_id) >= config.credentials:
                raise CredentialFailure(409, TEXT_LIMIT)
            service.create_in_session(
                db=db,
                user_id=owner_id,
                kind=KIND,
                payload=payload,
                credential_id=identifier,
            )
        else:
            service.replace_in_session(
                db=db,
                credential_id=identifier,
                user_id=owner_id,
                expected_kind=KIND,
                payload=payload,
            )
            revocation_id = coding_revocations.enqueue(
                db,
                kind=coding_revocations.KIND_EGRESS_CREDENTIAL,
                owner_id=owner_id,
                host=host,
            )
        db.commit()
    except (CredentialConfigurationError, CredentialResolutionError):
        db.rollback()
        raise CredentialFailure(503, TEXT_UNAVAILABLE) from None
    except Exception:
        db.rollback()
        raise
    row = db.get(Credential, identifier)
    if not created:
        # The sessions that hold the old value drop it now.
        ok = coding_egress.forget(owner_id, host)
        if revocation_id is not None:
            if ok and (
                not coding_egress.egress_enabled() or coding_egress.control_present()
            ):
                coding_revocations.mark_confirmed(SessionLocal, revocation_id)
            else:
                code = (
                    "proxy_missing"
                    if not coding_egress.control_present()
                    else "proxy_unreachable"
                )
                coding_revocations.record_failure(
                    SessionLocal, revocation_id, error_code=code
                )
    return _view(row, payload), created


def _read(db: Any, row: Any, owner_id: str) -> Optional[dict[str, Any]]:
    try:
        return _service().resolve_in_session(
            db=db, credential_id=row.id, user_id=owner_id, expected_kind=KIND
        )
    except (CredentialConfigurationError, CredentialResolutionError):
        log.warning("A network credential could not be read.")
        return None


def read(db: Any, owner_id: str, host: str) -> dict[str, Any]:
    """The owner's credential for ``host`` as it is shown (never its value), or the 404."""
    row = None
    if exact_name(host):
        row = (
            db.query(Credential)
            .filter(
                Credential.id == credential_id(owner_id, host),
                Credential.owner_id == owner_id,
                Credential.kind == KIND,
            )
            .first()
        )
    payload = _read(db, row, owner_id) if row is not None else None
    if row is None or payload is None:
        raise CredentialFailure(404, TEXT_MISSING)
    return _view(row, payload)


def list_all(db: Any, owner_id: str) -> list[dict[str, Any]]:
    """The owner's credentials as they are shown, oldest first."""
    rows = (
        db.query(Credential)
        .filter(Credential.owner_id == owner_id, Credential.kind == KIND)
        .order_by(Credential.created_at, Credential.id)
        .all()
    )
    shown = []
    for row in rows:
        payload = _read(db, row, owner_id)
        if payload is not None:
            shown.append(_view(row, payload))
    return shown


def delete(db: Any, owner_id: str, host: str) -> None:
    """Remove the owner's credential for ``host``; the sessions that hold it drop it at once.
    Allowed whatever the operator's setting says: a credential can always be taken back.
    """
    deleted = 0
    revocation_id: Optional[str] = None
    if exact_name(host):
        deleted = (
            db.query(Credential)
            .filter(
                Credential.id == credential_id(owner_id, host),
                Credential.owner_id == owner_id,
                Credential.kind == KIND,
            )
            .delete(synchronize_session=False)
        )
        if deleted:
            revocation_id = coding_revocations.enqueue(
                db,
                kind=coding_revocations.KIND_EGRESS_CREDENTIAL,
                owner_id=owner_id,
                host=host,
            )
        db.commit()
    if not deleted:
        raise CredentialFailure(404, TEXT_MISSING)
    ok = coding_egress.forget(owner_id, host)
    if revocation_id is not None:
        if ok and (
            not coding_egress.egress_enabled() or coding_egress.control_present()
        ):
            coding_revocations.mark_confirmed(SessionLocal, revocation_id)
        else:
            code = (
                "proxy_missing"
                if not coding_egress.control_present()
                else "proxy_unreachable"
            )
            coding_revocations.record_failure(
                SessionLocal, revocation_id, error_code=code
            )


def present_hosts(db: Any, owner_id: Any, hosts: Iterable[str]) -> list[str]:
    """Which of ``hosts`` the owner has a credential for, from the rows alone: nothing is read
    or decrypted (what the instruction block says, never a value)."""
    if not isinstance(owner_id, str) or not owner_id:
        return []
    by_id = {credential_id(owner_id, host): host for host in set(hosts)}
    if not by_id:
        return []
    found = (
        db.query(Credential.id)
        .filter(
            Credential.id.in_(list(by_id)),
            Credential.owner_id == owner_id,
            Credential.kind == KIND,
        )
        .all()
    )
    return sorted(by_id[row[0]] for row in found if row[0] in by_id)


def session_credentials(owner_id: str, hosts: Iterable[str]) -> list[dict[str, str]]:
    """The proxy's entries (``host``, ``header``, ``value``) for the owner's credentials for
    ``hosts``, the hosts that a Run's snapshot names and its list still holds. A credential
    that cannot be read or is not valid is left out, and its requests go without one."""
    names = sorted(set(hosts))[: wire_rules.MAX_DECLARED]
    by_id = {credential_id(owner_id, host): host for host in names if exact_name(host)}
    if not by_id:
        return []
    entries: list[dict[str, str]] = []
    with SessionLocal() as db:
        rows = (
            db.query(Credential)
            .filter(
                Credential.id.in_(list(by_id)),
                Credential.owner_id == owner_id,
                Credential.kind == KIND,
            )
            .all()
        )
        for row in rows:
            payload = _read(db, row, owner_id)
            host = by_id.get(row.id)
            if payload is None or host is None or payload.get("host") != host:
                continue
            kind, username = payload.get("kind"), payload.get("username")
            header, value = payload.get("header"), payload.get("value")
            if not wire_rules.fields_valid(kind, username, header, value):
                log.warning("A network credential is not valid and is not used.")
                continue
            entries.append(wire_rules.wire_entry(host, kind, username, header, value))
    return sorted(entries, key=lambda entry: entry["host"])


def forget_owner(owner_id: str) -> None:
    """The owner's account is being erased: every session drops the owner's credentials."""
    coding_egress.forget(owner_id)


def forget_owner_later(owner_id: str) -> None:
    """The same, without waiting for the proxy (the erasure's quarantine does not wait)."""
    threading.Thread(target=forget_owner, args=(owner_id,), daemon=True).start()
