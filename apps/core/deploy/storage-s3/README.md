# Durable S3 Storage Infrastructure (Terraform)

Parameterized, secret-free Terraform module for Project David managed production
durable file storage (`STORAGE_BACKEND=s3`). Do not commit `*.tfvars` files,
account IDs, bucket names, ARNs, or state files containing environment details.

## What this provisions
- Private S3 bucket (`BucketOwnerEnforced`, all four public-access blocks enabled)
- Versioning enabled + lifecycle cleanup for noncurrent versions and incomplete multipart uploads
- Server-side encryption (SSE-KMS when `kms_key_arn` is provided, otherwise SSE-S3 AES256)
- Bucket policy denying non-TLS (`aws:SecureTransport == false`) requests
- Optional server access logging
- Least-privilege IAM policy scoped to the bucket and `object_prefix` (for workload IAM roles)
- Optional S3 request metrics and 5xx CloudWatch alarm

## Usage
```bash
cd apps/core/deploy/storage-s3
terraform init
terraform plan \
  -var="name_prefix=projectdavid-prod" \
  -var="bucket_name=<unique-bucket-name>" \
  -var="object_prefix=prod/files" \
  -var="kms_key_arn=<optional-kms-key-arn>"
```

Attach the output `workload_iam_policy_arn` to the production workload IAM role
(do **not** create static IAM access keys). On EC2, do not attach it to the instance's role:
every container that can reach the metadata service would get its rights. Use
[workload identity](../workload-identity/README.md) instead, whose roles give each workload only
its own rights; it replaces this policy and sets `STORAGE_S3_HARD_DELETE_VERSIONS=false`, because
its purge service removes versions. Then configure:

```env
STORAGE_BACKEND=s3
STORAGE_S3_BUCKET=<bucket_name>
STORAGE_S3_REGION=<aws-region>
STORAGE_S3_PREFIX=prod/files
STORAGE_S3_HARD_DELETE_VERSIONS=true
```
