# Project David — Local Development with Billing

## Prerequisites

- Python and pip
- Docker Engine 28 or later, with Docker Compose
- Local checkout of `projectdavid-portal`
- An AWS Bedrock API key (calls to real models cost money)
- A Stripe sandbox (test mode) secret key, if testing payments

## 1. Install the platform

```powershell
pip install projectdavid-platform
```

## 2. Create a runtime directory

```powershell
mkdir projectdavid-dev
cd projectdavid-dev
```

## 3. Initialize and start Core

```powershell
pdavid --environment dev --mode up
pdavid bootstrap-admin --credential-file credentials/admin-api-key
```

The platform automatically generates the runtime configuration
and internal credentials. The Portal reads the admin key from the
file that the second command writes.

The `dev` environment uses Samba storage.

## 4. Configure managed inference

Open the generated `.env` file:

```powershell
notepad .env
```

Add or update the following settings, replacing the placeholders
with your own values:

```dotenv
# AWS Bedrock
BEDROCK_ENABLED=true
BEDROCK_BASE_URL=https://bedrock-runtime.eu-west-2.amazonaws.com/openai/v1

# Managed inference
INFERENCE_USAGE_PERSISTENCE=1
MANAGED_BILLING_ROUTING_ENABLED=true

# Security contact (the web reader identifies itself with it)
PROJECTDAVID_SEC_CONTACT=<SECURITY_CONTACT_EMAIL>
```

Save your Bedrock API key in a file of its own, outside any
repository. The next step mounts it into Core.

## 5. Provision billing

Choose one of the following options.

### Option A — Managed inference and vector storage billing

```powershell
pdavid provision-billing `
    --portal-dir "<PATH_TO_PORTAL_REPOSITORY>" `
    --bedrock-key-file "<PATH_TO_BEDROCK_KEY_FILE>"
```

### Option B — Include platform-tool billing

```powershell
pdavid provision-billing `
    --portal-dir "<PATH_TO_PORTAL_REPOSITORY>" `
    --bedrock-key-file "<PATH_TO_BEDROCK_KEY_FILE>" `
    --platform-tools
```

Option B also creates the platform-tool bridge secret and a
placeholder policy that charges one nanodollar for a `file_search`;
edit `credentials/platform-tool-bridge-policy.json` to try a price of
your own. An existing secret or policy is kept.

### Option C — Include sandbox time billing

Add `--sandbox-time` to either command above to bill the time of
coding sessions:

```powershell
pdavid provision-billing `
    --portal-dir "<PATH_TO_PORTAL_REPOSITORY>" `
    --bedrock-key-file "<PATH_TO_BEDROCK_KEY_FILE>" `
    --sandbox-time
```

This creates the sandbox bridge secret and a placeholder policy that
charges one nanodollar a second of session time; edit
`credentials/sandbox-bridge-policy.json` to try a price of your own.
An existing secret or policy is kept. Without the option, sandbox time
is not billed.

Billing provisioning automatically handles:

- Billing bridge credentials.
- Billing transport configuration.
- Read-only billing credential mounts, including the Bedrock key.
- The Portal's local certificate authority, which Core trusts for
  its calls to the Portal.
- Core-to-Portal network discovery.
- Portal billing environment configuration.
- Preservation of existing billing credentials.

Do not manually duplicate the generated billing configuration.

### Linux only

The Portal backend and Core's ingestion worker run as user and
group `10001`, and the bridge secrets and the admin key are
readable by their owner only. Give that group read access:

```bash
sudo chgrp 10001 credentials/*-secret credentials/admin-api-key
sudo chmod g+r credentials/*-secret credentials/admin-api-key
```

## 6. Apply the billing configuration

From the Core runtime directory:

```powershell
pdavid --mode up
```

## 7. Configure and validate Portal

Navigate to the Portal frontend directory:

```powershell
cd "<PATH_TO_PORTAL_REPOSITORY>\apps\frontend"
```

Put your Stripe sandbox key in the Portal's local secret files if
testing payments. The Portal repository says where they go.

Validate the Portal configuration:

```powershell
python deploy/dev_compose.py --check-only
```

Resolve any reported configuration errors before proceeding.

## 8. Start Portal

```powershell
python deploy/dev_compose.py up -d --build
```

## 9. Verify the deployment

The Portal repository has a local end-to-end check that runs the
list below, without AWS or Stripe accounts. By hand:

- [ ] Core API is healthy.
- [ ] Ingestion worker is healthy.
- [ ] Portal is accessible.
- [ ] Managed inference works.
- [ ] Token usage appears in the usage report.
- [ ] Wallet deductions are correct.
- [ ] Vector storage billing works.
- [ ] Platform-tool billing works, if enabled.

Vector storage is billed only for accounts an operator has
enrolled. To enrol a new account that has no files yet:

```powershell
docker exec fastapi_cosmic_catalyst python -m src.api.entities_api.daemons.reconcile_vector_storage_billing <CORE_USER_ID> --enroll-empty
```

## Current limitations

- This procedure needs a platform release that has the options
  above. Until then, install the platform from this repository:
  `pip install -e packages/platform`.
- It also needs a Portal checkout that exports its certificate
  authority; `pdavid provision-billing` says so if yours does not.
- A fresh install has been checked end to end with a stand-in for
  Bedrock, not with real models.
