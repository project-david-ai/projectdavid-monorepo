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
until step 7 passes: from step 3 on, a release fails its preflight and rolls back. The host keeps
the role it has until step 5, so everything before that step is undone on the host alone.

1. **Identities.** In `terraform/`, plan and apply. Set `name_prefix`, `data_bucket_name`,
   `object_prefix` (the value of `STORAGE_S3_PREFIX`), `backup_bucket_names`, and `kms_key_arn` if
   the bucket uses SSE-KMS. If the Core host has a role today that holds the storage rights, set
   `transition_role_arn` to it and `core_instance_arn` to the host: the workload roles then trust
   that role too, from that instance only, so the two services can move to the broker first. The
   role holds those rights already, so this gives nobody anything new. If your account only lets
   roles be made under certain IAM paths and with permissions boundaries, set `role_paths`,
   `permissions_boundaries` and `instance_profile_path`. Name in `management_only_hosts` the other
   hosts that step 8 gives a role of their own. If a bucket policy names the old role, to allow or
   to deny it, add the new roles. Set `connect_owner_accounts` only if owners may connect their own
   AWS accounts ([below](#owners-own-aws-accounts)).
   Check the policies (read-only):
   ```bash
   python3 permission_matrix.py --bucket BUCKET --prefix PREFIX --backup-bucket BACKUPS
   ```
2. **Broker.** Copy this directory to the host. Write the configuration from
   `workload-identity.example.json` with your region, Compose project, the Terraform outputs, the
   bucket, the prefix and the user ids of the two containers (`docker exec CONTAINER id -u`). Then:
   ```bash
   sudo ./install.sh --config workload-identity.json
   sudo /usr/bin/python3 -I /usr/local/lib/projectdavid/workload_broker.py \
     --config /etc/projectdavid/workload-identity.json --check    # assumes every role once
   ```
3. **Services.** Copy `docker-compose.workload-identity.yml` beside the runtime's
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
4. **Firewall and metadata options.**
   ```bash
   sudo ./install.sh --enable-guard
   aws ec2 modify-instance-metadata-options --instance-id INSTANCE --http-endpoint enabled \
     --http-tokens required --http-put-response-hop-limit 1 --http-protocol-ipv6 disabled
   ```
5. **Host role.** Replace the Core host's instance profile with the output
   `core_host_instance_profile`, then restart the SSM agent and the broker
   (`systemctl restart projectdavid-workload-broker`) so that both take the new role. Confirm that
   a Session Manager session opens, that the `--check` of step 2 passes, that
   `aws s3api head-bucket --bucket BUCKET` on the host now answers 403, and that the application
   still uploads and downloads a file. Going back from here means giving the host its old profile
   again, so have someone who may do that at hand.
6. **End the transition.** If you set `transition_role_arn`, clear it and apply again.
7. **Preflight.** The model holds settings, so pipe it straight in and do not print it:
   ```bash
   docker compose -p PROJECT -f docker-compose.yml [-f ...] -f docker-compose.workload-identity.yml \
     config --format json |
     sudo /usr/bin/python3 -I /usr/local/lib/projectdavid/workload_preflight.py
   ```
   It must end with `all checks passed`. Set the workflow variable `CORE_WORKLOAD_IDENTITY` to
   `enforced`, so that a release also checks the metadata options. Then remove any temporary
   metadata rules: `sudo ./retire-temporary-rules.sh CHAIN`.
8. **Other hosts and old credentials.** Give the other hosts their management-only profiles, or
   let them keep the old role. Change a host's role only once you have confirmed that it uses no
   AWS storage, and check what else it uses its role for, such as publishing metrics or logs: a
   new role has only what Terraform gives it. Either way, keep their containers from the metadata
   service too: copy this directory there, run `sudo ./install.sh --no-workloads --enable-guard`,
   set the hop limit to 1 as in step 4, and check with
   `sudo /usr/bin/python3 -I /usr/local/lib/projectdavid/workload_preflight.py --no-workloads`.
   Then remove the storage policy from the old shared role, and revoke its active sessions (IAM,
   the role, "Revoke sessions"): a container may have taken credentials before the cutover. The
   AWS managed policy for Systems Manager also allows reading any Parameter Store value, so rotate
   secrets kept there that a container could have read.
9. **Backups.** Confirm that the next scheduled database backup succeeds.

## Rollback (interim mode)

Restores the two services' access without giving any other container the metadata service. They
then use the host's own role again, so that role needs their storage rights. Until step 5 the host
still has the role it had, which holds them. After step 5, give the host that profile back first,
or apply Terraform with `interim_mode=true`, which gives the new host role the workloads' policies
(a permissions boundary that keeps the host away from storage rules this out).

1. Set `"mode": "interim"` in the configuration and run `sudo ./install.sh --config FILE` and
   `sudo ./install.sh --enable-guard`.
2. Set the hop limit to 2 (the command in step 4, with `--http-put-response-hop-limit 2`).
3. Beside `docker-compose.yml`, replace `docker-compose.workload-identity.yml` with
   `docker-compose.workload-identity-interim.yml`, and recreate `api` and `ingestion-worker`.
4. Run the preflight with the interim overlay; set `CORE_WORKLOAD_IDENTITY` to `interim`.

In this mode erasure removes versions as it did before the cutover, so check that
`STORAGE_S3_HARD_DELETE_VERSIONS` is still what it was then.

Return to the enforced mode with cutover steps 2 to 7. If the host is back on its old role, set
`transition_role_arn` (step 1) again first. Only one of the two overlays may be present.

## Owners' own AWS accounts

Optional, and off until you do this. An owner can open their own AWS account, to read, to AWS's MCP server with
a role that they make there ([Core's guide](../../MCP.md)). Core asks AWS for that role with the API's identity:

1. Apply Terraform with `connect_owner_accounts = true`. It gives the API's role, and no other, the right to ask for
   roles of other accounts, with an external ID, and denies it every role of your own account. A permissions
   boundary of that role has to allow `sts:AssumeRole` too.
2. Set `MCP_AWS_PRINCIPAL_ARN` in the API's `.env` to the output `core_api_role_arn`, and recreate `api` as in step 3
   of the cutover. In the interim mode the API runs with the host's role: then this is its ARN, and the policy
   `terraform/policies/owners-aws-accounts.json` belongs on it.
3. Register `https://aws-mcp.us-east-1.api.aws/mcp` as an owner and ask for
   `GET /v1/mcp/servers/{id}/aws-role`: it answers `"available": true`. If not, the API's log says why.

To end it, empty the setting and recreate `api`. No role is used from then on, whatever owners stored.

## Operating it

- Change the firewall rules with `sudo systemctl reload projectdavid-metadata-guard`. The unit
  refuses `stop` and `restart`, because Docker requires it and every container would restart.
- The broker may be restarted at any time (`systemctl restart projectdavid-workload-broker`); the
  services keep their sessions and reconnect.
- Logs: `journalctl -u projectdavid-workload-broker` (refusals by code, purges by a hash of the key).
- In the interim mode, a container that someone connects to `pd-imds0` by hand reaches the
  metadata service until the next preflight refuses it.
- A new service that needs AWS needs its own role, workload entry, socket directory and overlay.
