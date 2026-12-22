variable "name_prefix" {
  type        = string
  description = "Short prefix for IAM policy and CloudWatch alarm names."
}

variable "bucket_name" {
  type        = string
  description = "Globally unique S3 bucket name for durable customer files."
}

variable "object_prefix" {
  type        = string
  description = "Optional namespace prefix inside the bucket (must match STORAGE_S3_PREFIX)."
  default     = ""
}

variable "kms_key_arn" {
  type        = string
  description = "Optional KMS key ARN for SSE-KMS. When empty, SSE-S3 (AES256) is used."
  default     = ""
}

variable "noncurrent_version_retention_days" {
  type        = number
  description = "Days to retain noncurrent object versions before lifecycle expiration."
  default     = 30
}

variable "abort_incomplete_multipart_days" {
  type        = number
  description = "Days before aborting incomplete multipart uploads."
  default     = 7
}

variable "access_log_bucket_name" {
  type        = string
  description = "Optional S3 bucket name for server access logs."
  default     = ""
}

variable "access_log_prefix" {
  type        = string
  description = "Key prefix for server access logs."
  default     = "s3-access-logs/"
}

variable "enable_request_metrics_and_alarms" {
  type        = bool
  description = "Enable S3 request metrics and the 5xx CloudWatch alarm."
  default     = true
}

variable "alarm_topic_arn" {
  type        = string
  description = "Optional SNS topic ARN to notify on storage alarms."
  default     = ""
}

variable "tags" {
  type        = map(string)
  description = "Common tags applied to created resources."
  default     = {}
}
