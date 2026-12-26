variable "name_prefix" {
  type        = string
  description = "Short prefix for the roles and instance profiles."
}

variable "data_bucket_name" {
  type        = string
  description = "The object bucket of durable files (STORAGE_S3_BUCKET)."
}

variable "object_prefix" {
  type        = string
  description = "The prefix of the deployment's objects (STORAGE_S3_PREFIX); empty for the whole bucket."
  default     = ""
}

variable "backup_bucket_names" {
  type        = list(string)
  description = "Backup buckets that no host or workload role here may touch."
  default     = []
}

variable "kms_key_arn" {
  type        = string
  description = "KMS key of the object bucket, when it uses SSE-KMS."
  default     = ""
}

variable "core_instance_arn" {
  type        = string
  description = "Optional. Only this instance's role credentials may then assume the workload roles."
  default     = ""
}

variable "core_host_extra_policy_arns" {
  type        = list(string)
  description = "Management policies that the Core host needs besides AmazonSSMManagedInstanceCore."
  default     = []
}

variable "management_only_hosts" {
  type        = list(string)
  description = "Names of the hosts that only need management: each gets a role and instance profile of its own."
  default     = []
}

variable "interim_mode" {
  type        = bool
  description = "Interim arrangement and rollback: the Core host role also holds the workloads' S3 policies."
  default     = false
}

variable "tags" {
  type        = map(string)
  description = "Common tags applied to created resources."
  default     = {}
}
