# Project David — Local Development Setup

Deploy a standalone Core development environment without
Portal, Stripe or managed billing.

## Prerequisites

- Python and pip
- Docker and Docker Compose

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

The platform automatically generates:

- Runtime configuration (.env)
- Docker Compose configuration
- Internal credentials
- Persistent storage configuration

The dev environment uses Samba storage.

## 4. Bootstrap the administrator

```powershell
pdavid bootstrap-admin
```

## 5. Give a caller a model

Core keeps no key of a model provider in its settings. A caller registers
a key of their own for Together AI, Hyperbolic or DeepSeek, with the SDK
or `POST /v1/provider-keys`, and names it with each request:
[apps/core/docs/inference.md](apps/core/docs/inference.md), section 3.

Models on a server of your own need no key. `pdavid --mode up --ollama`
starts one.

## 6. Change a setting

Edit the generated `.env` file, then apply it:

```powershell
pdavid --mode up
```

## 7. Verify the deployment

```powershell
docker compose ps
```

## 8. Manage the stack

### View logs

```powershell
pdavid --mode logs
```

### Stop the stack without deleting data

```powershell
pdavid --mode down_only
```

### Restart the stack

```powershell
pdavid --mode up
```

## Billing

Billing is opt-in.

Standalone local development does not require:

- Portal
- Stripe
- Billing bridge credentials
- Billing policies
- Managed billing configuration
- Billing provisioning

For billing-enabled development, see
[LOCAL_DEV_BILLING_SETUP.md](LOCAL_DEV_BILLING_SETUP.md).

## Current limitations

This procedure assumes a platform release incorporating
the latest configuration changes.

Complete fresh-install acceptance remains outstanding.
