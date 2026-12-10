# Feature Specification: Distribution and licensing

**Feature Branch**: `011-distribution-licensing`

**Created**: 2026-12-10

**Status**: Baseline (reverse-engineered from the existing code; not a new feature)

**Input**: The Distribution and licensing bounded context of the platform baseline
([001-platform-baseline](../001-platform-baseline/spec.md)), reverse-engineered from the code on
`dev` (commit 25af2f7). Do not modify the existing code.

Distribution and licensing covers the operator's side of the platform: the `projectdavid_platform`
CLI that installs and runs a deployment validates an offline license signed by Project David,
and allows a finite grace period without one. It is a separate deployment concern with no tenant
data. Its rules are the invariants `INV-DST-01` and `INV-DST-02` in
[contracts/invariants.md](contracts/invariants.md), proved by tests in
`tests/invariants/test_distribution.py`. Where the code does not keep a rule, the rule still
stands and the shortfall is a registered gap.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Only genuine, current licenses run (Priority: P2)

An operator installs the platform with a license file. The CLI accepts it only if Project David
signed it and it has not expired; without a license it runs for a finite grace period and then
stops.

**Why this priority**: commercial protection of the platform; no tenant data is at stake, so it
ranks after the tenant-facing contexts.

**Independent Test**: `cd tests/invariants && python -m pytest test_distribution.py -k
"trust_anchor_and_unexpired or finite"`.

**Acceptance Scenarios**:

1. **Given** a license signed by the trust anchor and valid for 90 days, **When** it is
   validated, **Then** it is valid and runnable, with its organisation and remaining days
   (INV-DST-01).
2. **Given** a tampered, extended, foreign-signed or malformed license, **When** it is validated,
   **Then** it is invalid; **Given** an expired one, **Then** it is expired; neither is runnable
   (INV-DST-01).
3. **Given** no license, **When** the CLI first runs, **Then** it records the start of the grace
   period and runs; **Given** a grace start more than 30 days ago, **Then** it is missing and not
   runnable (INV-DST-01).

---

### User Story 2 - Nothing local can extend trust (Priority: P3)

Nothing on the operator's machine, neither an environment variable nor a file the CLI writes,
can replace the trust anchor or renew the grace period.

**Why this priority**: a replaceable anchor turns licensing into an honour system.

**Independent Test**: `cd tests/invariants && python -m pytest test_distribution.py -k
"replace_the_license or renew"`.

**Acceptance Scenarios**:

1. **Given** `PDAVID_PUBLIC_KEY_B64` set to an attacker's key and a license the attacker signed,
   **When** it is validated, **Then** it is not runnable (INV-DST-02; fails today: GAP-08).
2. **Given** a grace marker dated in the future, **When** the CLI runs, **Then** the grace period
   is not extended beyond 30 days (INV-DST-02; fails today: GAP-08).

### Edge Cases

- A license signed with a naive timestamp raises `TypeError` instead of returning invalid (side
  finding, task T007).
- The grace marker lives at `~/.pdavid/.grace_start`; the license is looked up from the explicit
  path, `PDAVID_LICENSE_PATH`, the working directory and `~/.pdavid/`.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001** (validity): Only a license signed by the trust anchor and unexpired MUST be valid,
  and the unlicensed grace period MUST be finite. Invariant: INV-DST-01.
- **FR-002** (local trust): Neither runtime configuration nor local state MUST be able to replace
  the trust anchor or renew the grace period. Invariant: INV-DST-02 (violated: GAP-08).

### Key Entities *(include if feature involves data)*

- **License** (value object, validated offline): Ed25519-signed payload with organisation and
  expiry; the result carries a status (`valid`, `grace`, `expired`, `invalid`, `missing`).
- **Grace marker**: the local record of the first unlicensed run.

Full model: [data-model.md](data-model.md).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Both licensing invariants are proved by at least one test (4 test functions);
  checked by `test_registry.py`.
- **SC-002**: All 3 required licensing mutants are killed; checked by
  `python mutation/run_kill_list.py --context distribution`.
- **SC-003**: After remediation, GAP-08 (medium) is closed: the anchor is pinned in code and a
  future-dated marker gives no grace, both detected by their strict expected failures turning
  into unexpected passes.

## Assumptions

- The code on `dev` at 25af2f7 is the behaviour specified; remediation lands in the legacy
  `projectdavid-platform` repository first (AGENTS.md forbids edits under `packages/`).
- The license signing key never enters the repository; the suite signs test licenses with keys
  generated at test time.
- Licensing protects distribution, not tenant data; it is out of the tenant-isolation scope of
  the constitution's principle I.
