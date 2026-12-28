# Data model: Distribution and licensing

Reverse-engineered from `packages/platform/projectdavid_platform/license_validator.py` (the license)
and `start_orchestration.py`, `runtime_reconcile.py` and `credential_handoff.py` (the runtime
directory). Invariant ids refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### License (value object, validated offline)

| Part | Meaning | Rule |
|---|---|---|
| payload | organisation, expiry and terms | must verify under the trust anchor's Ed25519 key (INV-DST-01). The validator reads the expiry, the customer and the organisation; the issuer also writes `max_nodes` and `features`, which nothing enforces |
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

## Runtime (the runtime directory)

Reverse engineered from `dev` at e0e16e4 (2026-12-26). Every address in it parses and names a port
that the stack's service listens on (INV-DST-04, GAP-216 closed).

| File | Holds | Rule |
|---|---|---|
| `.env` | the deployment's secrets and settings | made once; upgrades only add to it and migrate obsolete defaults (FR-007); written for its owner alone, a generated one tightened, and no secret of it printed (INV-DST-03) |
| compose files and a generated overlay | the stack | the operator's own files are not edited (FR-007) |
| the admin credential file (on request) | the admin key | owner-only, written atomically (FR-005) |
| `.projectdavid-instance-id` | a non-secret identity of the runtime | created once, owner-only |
| billing bridge secrets and overlay (on request) | the bridge credentials | owner-only (FR-008) |

## Relationships to other contexts

None at run time: licensing gates the operator CLI that deploys the platform. It shares no data
with the tenant-facing contexts.
