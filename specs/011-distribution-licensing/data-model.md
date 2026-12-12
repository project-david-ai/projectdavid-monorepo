# Data model: Distribution and licensing

Reverse-engineered from `packages/platform/projectdavid_platform/license_validator.py`. Invariant
ids refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### License (value object, validated offline)

| Part | Meaning | Rule |
|---|---|---|
| payload | organisation, expiry and terms | must verify under the trust anchor's Ed25519 key (INV-DST-01) |
| signature | Ed25519 over the payload | tampered, extended or foreign-signed: `invalid` (INV-DST-01) |
| expiry | end of validity, with a time zone | past: `expired`, not runnable; without a time zone: `invalid` (INV-DST-01) |
| trust anchor | the public key | the constant `_PDAVID_PUBLIC_KEY`, read by `_get_public_key`; nothing at run time replaces it (INV-DST-02, GAP-08 closed), so a key rotation is a release. `PDAVID_PUBLIC_KEY_B64` is no longer read |

Lookup order: the explicit path, `PDAVID_LICENSE_PATH`, the working directory, `~/.pdavid/`.

`LicenseResult.status`: `valid` and `grace` are runnable; `expired`, `invalid` and `missing` are
not.

### Grace marker

`~/.pdavid/.grace_start` holds the ISO time, with a time zone, of the first unlicensed run.
Within 30 days (`GRACE_PERIOD_DAYS`) the result is `grace`; after that, `missing`. A marker that
cannot be read (not a file, not text, not a date), that has no time zone, or that is dated more
than a day ahead of the clock (`GRACE_CLOCK_SKEW`) gives no grace: `missing` (INV-DST-02, GAP-08
closed). Inside that tolerance, which covers a clock set to the wrong time zone and corrected
later, the age counts as zero and is never negative. Deleting the marker starts the period
again; an offline check cannot prevent that, and the license is the control.

## Relationships to other contexts

None at run time: licensing gates the operator CLI that deploys the platform. It shares no data
with the tenant-facing contexts.
