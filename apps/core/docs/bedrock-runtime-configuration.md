# Optional Bedrock runtime configuration

Bedrock is disabled by default and remains uncommissioned at the transport
boundary. Enabling the configuration below does not enable billable dispatch.
No change to existing generated secrets is required.

Use a private, operator-owned Compose configuration for the `api` service.
For example (replace the file path and region at deployment time):

```yaml
services:
  api:
    environment:
      BEDROCK_ENABLED: "false"
      BEDROCK_BASE_URL: "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1"
      BEDROCK_API_KEY_FILE: "/run/secrets/bedrock_api_key"
    secrets:
      - bedrock_api_key
secrets:
  bedrock_api_key:
    file: /absolute/private/path/bedrock_api_key
```

The credential file contains an externally issued Bedrock bearer token, not a
Project David-generated secret. Keep the host file outside the checkout and
shared artifact directory. Ensure the API process can read the mount. Do not
put the token in the shared `.env`, Docker image, command arguments, logs,
sandbox, browser, or ingestion services. Use the existing operator-owned
Compose configuration with Platform; do not use Q's release override as a
secret injection mechanism. Preserve local settings during upgrades.

Do not configure a production workload identity until access to instance
metadata from untrusted execution services has been verified denied. This
change does not implement token refresh, commercial admission, provider-specific
final usage accounting, or the private managed-model mapping.
