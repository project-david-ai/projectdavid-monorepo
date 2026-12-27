"""Private Core-to-Portal transport. No wallet, tariff or customer authority."""

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from src.api.entities_api.utilities.trust_store import internal_trust_store

MAX_INT = 2**63 - 1
HOUR_US = 3_600_000_000
TARIFF = "vector-storage-dev-v1"


class StorageBridgeUnavailable(RuntimeError):
    pass


class StorageCreditUnavailable(StorageBridgeUnavailable):
    """A definitive 402 from the authenticated Portal admission endpoint."""


def fingerprint(payload):
    return hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode()
    ).hexdigest()


def require(condition):
    if not condition:
        raise StorageBridgeUnavailable("Vector storage funding unavailable.")


def digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def quantity(value):
    return type(value) is int and 0 <= value <= MAX_INT  # noqa: E721


def money(value):
    require(isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,18}", value))
    result = int(value)
    require(quantity(result))
    return result


def shape(data, keys):
    require(isinstance(data, dict) and set(data) == set(keys.split()))


@dataclass(frozen=True)
class VectorStorageBridge:
    base_url: str
    secret: str = field(repr=False)

    @classmethod
    def load(cls):
        require(os.getenv("VECTOR_STORAGE_BILLING_TRANSPORT") == "1")
        try:
            url = os.environ["VECTOR_STORAGE_BRIDGE_URL"].rstrip("/")
            parsed = urlsplit(url)
            require(
                parsed.scheme in ("http", "https")
                and parsed.hostname
                and parsed.username is None
                and parsed.password is None
                and not (parsed.path or parsed.query or parsed.fragment)
                and not any(c.isspace() for c in url)
                and "\\" not in url
                and (
                    parsed.scheme == "https"
                    or os.getenv("VECTOR_STORAGE_ALLOW_DEV_HTTP") == "1"
                )
            )
            _ = parsed.port
            path = Path(os.environ["VECTOR_STORAGE_BRIDGE_SECRET_FILE"])
            require(path.is_absolute() and path.is_file())
            with path.open("rb") as handle:
                secret = handle.read(129).decode("ascii").strip()
            require(digest(secret))
            inference = os.getenv("MANAGED_BILLING_BRIDGE_SECRET_FILE")
            if inference:
                with Path(inference).open("rb") as handle:
                    require(secret.encode() != handle.read(129).strip())
            internal_trust_store()
            return cls(url, secret)
        except (KeyError, OSError, ValueError, UnicodeError):
            raise StorageBridgeUnavailable(
                "Vector storage funding unavailable."
            ) from None

    def _post(self, action, body):
        try:
            with httpx.Client(
                timeout=httpx.Timeout(15.0, connect=5.0),
                verify=internal_trust_store(),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                response = client.post(
                    f"{self.base_url}/internal/vector-storage/v1/{action}",
                    json=body,
                    headers={"Authorization": "Bearer " + self.secret},
                )
                if response.status_code == 402 and action in ("authorize", "renew"):
                    raise StorageCreditUnavailable(
                        "Insufficient vector storage credit."
                    )
                require(response.status_code == 200)
                return response.json()
        except (httpx.HTTPError, ValueError):
            raise StorageBridgeUnavailable(
                "Vector storage funding unavailable."
            ) from None

    def open_existing(self, body):
        data = self._post("open-existing", body)
        require(
            data
            == dict(
                payer=body["payer"],
                enrollment_digest=fingerprint(body),
                enrolled_at_us=body["at_us"],
                tariff_version=TARIFF,
            )
        )

    def enroll(self, body):
        data = self._post("enroll", body)
        until = (body["at_us"] // HOUR_US + 1) * HOUR_US
        require(
            data
            == dict(
                payer=body["payer"],
                enrollment_digest=fingerprint(body),
                enrolled_at_us=body["at_us"],
                initial_funded_until_us=until,
                tariff_version=TARIFF,
            )
        )
        return data

    def grant(
        self, action, body, until, *, cursor_us=None, owner_seq=None, indexed_bytes=None
    ):
        require(action in ("authorize", "renew"))
        data = self._post(action, body)
        shape(
            data, "authorization_id binding_digest valid_until_us reserved_nanos state"
        )
        reserve = money(data["reserved_nanos"])
        require(
            data["authorization_id"] == body["authorization_id"]
            and data["state"] == "pending"
            and type(data["valid_until_us"]) is int  # noqa: E721
            and data["valid_until_us"] == until
        )
        if action == "authorize":
            evidence = dict(
                authorization_id=body["authorization_id"],
                proposal=body["change"],
                tariff_version=TARIFF,
                quoted_at_us=body["quoted_at_us"],
                valid_until_us=until,
                reserved_nanos=reserve,
            )
        else:
            require(all(quantity(v) for v in (cursor_us, owner_seq, indexed_bytes)))
            evidence = dict(
                kind="renewal",
                authorization_id=body["authorization_id"],
                owner=body["payer"],
                owner_seq=owner_seq,
                indexed_bytes=indexed_bytes,
                quoted_at_us=body["quoted_at_us"],
                valid_until_us=until,
                reserved_nanos=reserve,
                tariff_version=TARIFF,
                cursor_us=cursor_us,
            )
        require(data["binding_digest"] == fingerprint(evidence))
        return data

    def publication(self, body):
        data = self._post("publication", body)
        shape(data, "op_key receipt_digest owner_seq")
        change = body["change"]
        if isinstance(change, list):
            change = change[-1]
        require(
            data["op_key"] == change["op_key"]
            and type(data["owner_seq"]) is int  # noqa: E721
            and data["owner_seq"] == change["owner_seq"]
            and digest(data["receipt_digest"])
        )
        return data

    def outcome(self, action, body):
        require(action in ("reject", "reject-renewal", "confirm-renewal"))
        data = self._post(action, body)
        evidence = {k: v for k, v in body.items() if k != "payer"}
        if action != "reject":
            evidence["kind"] = "confirm" if action == "confirm-renewal" else "reject"
        require(
            data
            == dict(
                authorization_id=body["authorization_id"],
                outcome_digest=fingerprint(evidence),
                state="confirmed" if action == "confirm-renewal" else "rejected",
            )
        )
        return data

    def cutoff(self, body, *, kind):
        data = self._post("cutoff", body)
        evidence = {k: v for k, v in body.items() if k != "payer"}
        evidence.update(owner=body["payer"], tariff_version=TARIFF)
        require(
            data
            == dict(
                cutoff_us=body["cutoff_us"],
                receipt_digest=fingerprint(evidence),
                kind=kind,
            )
        )
        return data

    def close(self, body):
        data = self._post("close", body)
        shape(data, "receipt_digest amount_nanos")
        amount = money(data["amount_nanos"])
        require(
            data["receipt_digest"] == fingerprint(dict(**body, amount_nanos=amount))
        )
        return data["receipt_digest"]

    def settle(self, body):
        data = self._post("settle-day", body)
        shape(data, "day_end_us calculation_digest amount_nanos")
        require(
            data["day_end_us"] == body["day_end_us"]
            and digest(data["calculation_digest"])
        )
        money(data["amount_nanos"])
        return data
