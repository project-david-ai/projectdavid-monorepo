output "bucket_name" {
  description = "Durable storage S3 bucket name (set as STORAGE_S3_BUCKET)."
  value       = aws_s3_bucket.durable_storage.bucket
}

output "bucket_arn" {
  description = "Durable storage S3 bucket ARN."
  value       = aws_s3_bucket.durable_storage.arn
}

output "workload_iam_policy_arn" {
  description = "Attach to the Core workload IAM role (ECS task role, IRSA, or EC2 instance profile)."
  value       = aws_iam_policy.workload_access.arn
}
