# Project David — Local Development with Billing

## Prerequisites

- Python and pip
- Docker and Docker Compose
- Local checkout of `projectdavid-portal`
- AWS Bedrock credentials
- Stripe credentials (if testing payments)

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
```

The platform automatically generates the runtime configuration
and internal credentials.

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
BEDROCK_BASE_URL=https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1
BEDROCK_API_KEY_FILE=<CONTAINER_PATH_TO_BEDROCK_KEY>

# Managed inference
INFERENCE_USAGE_PERSISTENCE=1
MANAGED_BILLING_ROUTING_ENABLED=true
MANAGED_QWEN_VL_COMMISSIONING_USER_ID=<COMMISSIONING_USER_ID>

# Security contact
PROJECTDAVID_SEC_CONTACT=<SECURITY_CONTACT_EMAIL>
```

Ensure the Bedrock credential file is mounted read-only inside
the Core API container at the specified path.

## 5. Provision billing

Choose one of the following options.

### Option A — Managed inference and vector storage billing

```powershell
pdavid provision-billing `
    --portal-dir "<PATH_TO_PORTAL_REPOSITORY>"
```

### Option B — Include platform-tool billing

```powershell
pdavid provision-billing `
    --portal-dir "<PATH_TO_PORTAL_REPOSITORY>" `
    --platform-tools
```

Option B requires an existing platform-tool bridge secret
and policy file.

Billing provisioning automatically handles:

- Billing bridge credentials.
- Billing transport configuration.
- Read-only billing credential mounts.
- Core-to-Portal network discovery.
- Portal billing environment configuration.
- Preservation of existing billing credentials.

Do not manually duplicate the generated billing configuration.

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

Configure Stripe credentials if testing payments.

Validate the Portal configuration:

```powershell
python deploy/dev_compose.py --check-only
```

Resolve any reported configuration errors before proceeding.

## 8. Start Portal

Start Portal using its existing development launcher.

## 9. Verify the deployment

- [ ] Core API is healthy.
- [ ] Ingestion worker is healthy.
- [ ] Portal is accessible.
- [ ] Managed inference works.
- [ ] Token usage appears in the usage report.
- [ ] Wallet deductions are correct.
- [ ] Vector storage billing works.
- [ ] Platform-tool billing works, if enabled.

## Current limitations

- Bedrock credential mounting is not yet automated.
- Platform-tool billing requires an existing secret and policy.
- The commissioning user ID requirement for ordinary managed
  inference remains unverified.
- The exact Portal startup command remains to be documented.
- This procedure requires a platform release incorporating
  the latest configuration changes.
- Complete fresh-install acceptance remains outstanding.
