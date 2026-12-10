# Data model: Distribution and licensing

Reverse-engineered from `packages/platform/projectdavid_platform/license_validator.py`. Invariant
ids refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### License (value object, validated offline)

| Part | Meaning | Rule |
|---|---|---|
| payload | organisation, expiry and terms | must verify under the trust anchor's Ed25519 key (INV-DST-01) |
| signature | Ed25519 over the payload | tampered, extended or foreign-signed: `invalid` (INV-DST-01) |
| expiry | end of validity | past: `expired`, not runnable (INV-DST-01) |
| trust anchor | the public key | today `_get_public_key` prefers `PDAVID_PUBLIC_KEY_B64` from the environment (GAP-08); must be pinned in code (INV-DST-02) |

Lookup order: the explicit path, `PDAVID_LICENSE_PATH`, the working directory, `~/.pdavid/`.

`LicenseResult.status`: `valid` and `grace` are runnable; `expired`, `invalid` and `missing` are
not.

### Grace marker

`~/.pdavid/.grace_start` holds the ISO time of the first unlicensed run. Within 30 days
(`GRACE_PERIOD_DAYS`) the result is `grace`; after that, `missing`. A marker dated in the future
gives a negative age and an endless grace period today (GAP-08); local state must never renew
the grace period (INV-DST-02).

## Relationships to other contexts

None at run time: licensing gates the operator CLI that deploys the platform. It shares no data
with the tenant-facing contexts.
