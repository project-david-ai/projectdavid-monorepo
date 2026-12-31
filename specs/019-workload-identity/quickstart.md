# Quickstart: verifying workload identity

## In the repository

```bash
cd tests/invariants
python -m pytest test_workload_identity.py                # 25 passed
python mutation/run_kill_list.py --context workload       # 53 mutants
```

## The policies, against IAM

With credentials that may call `iam:SimulateCustomPolicy` (nothing is created or changed):

```bash
python3 apps/core/deploy/workload-identity/permission_matrix.py \
  --bucket BUCKET --prefix PREFIX --backup-bucket BACKUPS
```

It asks every role about every operation that matters, with and without an extra allow-all
policy attached, and compares each answer with the intended one.

## The host parts, on a lab host (run on 2026-12-26)

A systemd host (Ubuntu 24.04, Docker 29, Compose 2.40) with stand-ins for STS, S3 and the metadata
service, the installer and the overlay:

| Step | Result |
|---|---|
| `install.sh`, overlay, preflight | all checks passed |
| From another container: the API's socket, the metadata service | refused; unreachable |
| A host process, a host-network, privileged or Docker-socket container | refused or flagged |
| A static AWS key in a service | flagged |
| Recreate containers, restart the broker, restart Docker | still passes |
| Flush the guard's rules | restored by the timer within a minute |
| Restart or stop the guard unit | refused; a reload changes rules and touches no container |
| Reboot the host | guard, broker, then Docker; preflight passes |
| Interim mode | the two workloads reach the metadata service, no other container does; preflight passes |
| Back to enforced | preflight passes |

The lab found two faults that are fixed: the broker could not start without `CAP_FOWNER` (it now
sets a socket's mode before its owner), and restarting the guard unit restarted every container
(it now refuses a restart).

## Not verified here

- The IPv6 rules on a kernel with IPv6 (the lab's had none; the rules load and are checked).
- The Terraform against the AWS provider (formatted, not validated).
- Anything on a real deployment: that is the cutover ([tasks.md](tasks.md), phase 3).
