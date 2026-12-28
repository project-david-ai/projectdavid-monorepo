# Workload identity and metadata isolation (spec 019)

On AWS, this gives the API and the ingestion worker each their own short-lived credentials and
stops every container from reaching the instance metadata service. The host keeps it for
management. Without these files nothing changes: a local or self-hosted deployment needs no AWS.

| File | What it is |
|---|---|
| `workload_broker.py` | Host service: each workload's credentials on a socket of its own; removes object versions for erasure |
| `metadata-guard.nft`, `metadata-guard-interim.nft` | The firewall rules (enforced, interim) |
| `systemd/` | The broker's unit, the guard's unit and the timer that puts a removed rule back |
| `install.sh` | Installs the above on the host |
| `docker-compose.workload-identity.yml` | Points the two services at the broker |
| `docker-compose.workload-identity-interim.yml` | Interim mode and rollback: the two services on a bridge of their own |
| `workload_preflight.py` | Checks the host; the deployment engine runs it before and after each release |
| `permission_matrix.py` | Asks the IAM policy simulator whether the policies allow exactly the intended calls |
| `verify_live_permissions.py` | Asks S3 the same with a test object, from inside the containers |
| `retire-temporary-rules.sh` | Removes a temporary iptables chain once the guard is in place |
| `terraform/` | The roles, their policies and the instance profiles |

Design, limits and lab results: [specs/019-workload-identity](../../../../specs/019-workload-identity/spec.md).

## Requirements

- Linux with systemd, the system's `python3`, `nftables` and `python3-boto3` (the installer adds
  the last two if they are missing).
- Docker Engine; 28 or later for the interim mode.
- `STORAGE_BACKEND=s3`, bucket versioning on, and the release that contains this feature deployed.
- The deployment role may call `ec2:DescribeInstances`
  ([tools/deploy/core-iam-policy.json](../../../../tools/deploy/core-iam-policy.json)).
- A container with the Docker socket can reach any workload's socket, so the preflight refuses a
  host that runs one. The shipped training worker (Compose profile `training`) mounts none; a host
  Compose file that still gives it one must drop it first.

## Cutover

Take a recovery point first (a database backup, and confirm bucket versioning). Do not release
until step 7 passes: from step 4 on, a release fails its preflight and rolls back.

1. **Identities.** In `terraform/`, plan and apply with `interim_mode=true`, so that the new host
   role can do what the old one could. Set `name_prefix`, `data_bucket_name`, `object_prefix`
   (the value of `STORAGE_S3_PREFIX`), `backup_bucket_names`, and `kms_key_arn` if the bucket uses
   SSE-KMS. Name your other hosts in `management_only_hosts`, for step 8. If a bucket policy names
   the old role, to allow or to deny it, add the new roles.
   Check the policies (read-only):
   ```bash
   python3 permission_matrix.py --bucket BUCKET --prefix PREFIX --backup-bucket BACKUPS
   ```
2. **Host role.** Replace the Core host's instance profile with the output
   `core_host_instance_profile`, restart the SSM agent, and confirm that a Session Manager session
   opens and that the application still uploads and downloads a file.
3. **Broker.** Copy this directory to the host. Write the configuration from
   `workload-identity.example.json` with your region, Compose project, the Terraform outputs, the
   bucket, the prefix and the user ids of the two containers (`docker exec CONTAINER id -u`). Then:
   ```bash
   sudo ./install.sh --config workload-identity.json
   sudo /usr/bin/python3 -I /usr/local/lib/projectdavid/workload_broker.py \
     --config /etc/projectdavid/workload-identity.json --check    # assumes every role once
   ```
4. **Services.** Copy `docker-compose.workload-identity.yml` beside the runtime's
   `docker-compose.yml`, install this version of `tools/deploy/core-production.py` where the
   deployment engine runs it, and recreate the two services with the runtime's usual files plus
   the overlay:
   ```bash
   docker compose -p PROJECT -f docker-compose.yml [-f ...] \
     -f docker-compose.workload-identity.yml up -d --no-deps api ingestion-worker
   ```
   Upload, ingest, download and delete a file in the application. Then ask S3 with a test object:
   ```bash
   docker exec -i API python - api < verify_live_permissions.py            # prints KEY
   docker exec -i INGESTION python - ingestion --key KEY < verify_live_permissions.py
   docker exec -i API python - finish --key KEY < verify_live_permissions.py
   ```
   Add `--backup-bucket NAME` to any step to check that the backups cannot be listed.
5. **Host without data.** Apply Terraform again with `interim_mode=false`. The two services use the
   broker, so nothing changes for them. On the host, `aws s3api head-bucket --bucket BUCKET` now
   answers 403.
6. **Firewall and metadata options.**
   ```bash
   sudo ./install.sh --enable-guard
   aws ec2 modify-instance-metadata-options --instance-id INSTANCE --http-endpoint enabled \
     --http-tokens required --http-put-response-hop-limit 1 --http-protocol-ipv6 disabled
   ```
7. **Preflight.** The model holds settings, so pipe it straight in and do not print it:
   ```bash
   docker compose -p PROJECT -f docker-compose.yml [-f ...] -f docker-compose.workload-identity.yml \
     config --format json |
     sudo /usr/bin/python3 -I /usr/local/lib/projectdavid/workload_preflight.py
   ```
   It must end with `all checks passed`. Set the workflow variable `CORE_WORKLOAD_IDENTITY` to
   `enforced`, so that a release also checks the metadata options. Then remove any temporary
   metadata rules: `sudo ./retire-temporary-rules.sh CHAIN`.
8. **Other hosts and old credentials.** Give the other hosts their management-only profiles once you
   have confirmed that they use no AWS storage, and keep their containers from the metadata
   service too: copy this directory there, run `sudo ./install.sh --no-workloads --enable-guard`,
   set the hop limit to 1 as in step 6, and check with
   `sudo /usr/bin/python3 -I /usr/local/lib/projectdavid/workload_preflight.py --no-workloads`.
   Remove the storage policy from the old shared role,
   and revoke its active sessions (IAM, the role, "Revoke sessions"): a container may have taken
   credentials before the cutover. The AWS managed policy for Systems Manager also allows reading
   any Parameter Store value, so rotate secrets kept there that a container could have read.
9. **Backups.** Confirm that the next scheduled database backup succeeds.

## Rollback (interim mode)

Restores the two services' access without giving any other container the metadata service:

1. Apply Terraform with `interim_mode=true`.
2. Set `"mode": "interim"` in the configuration and run `sudo ./install.sh --config FILE` and
   `sudo ./install.sh --enable-guard`.
3. Set the hop limit to 2 (the command in step 6, with `--http-put-response-hop-limit 2`).
4. Beside `docker-compose.yml`, replace `docker-compose.workload-identity.yml` with
   `docker-compose.workload-identity-interim.yml`, and recreate `api` and `ingestion-worker`.
5. Run the preflight with the interim overlay; set `CORE_WORKLOAD_IDENTITY` to `interim`.

In this mode erasure removes versions as it did before the cutover, so check that
`STORAGE_S3_HARD_DELETE_VERSIONS` is still what it was then.

Return to the enforced mode with cutover steps 3 to 7. Only one of the two overlays may be present.

## Operating it

- Change the firewall rules with `sudo systemctl reload projectdavid-metadata-guard`. The unit
  refuses `stop` and `restart`, because Docker requires it and every container would restart.
- The broker may be restarted at any time (`systemctl restart projectdavid-workload-broker`); the
  services keep their sessions and reconnect.
- Logs: `journalctl -u projectdavid-workload-broker` (refusals by code, purges by a hash of the key).
- In the interim mode, a container that someone connects to `pd-imds0` by hand reaches the
  metadata service until the next preflight refuses it.
- A new service that needs AWS needs its own role, workload entry, socket directory and overlay.
