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

variable "connect_owner_accounts" {
  type        = bool
  description = "Let the API take the roles that owners make for it in their own AWS accounts. MCP_AWS_PRINCIPAL_ARN is then the output core_api_role_arn."
  default     = false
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

variable "transition_role_arn" {
  type        = string
  description = "Cutover only: the role the Core host has today. The workload roles also trust it, from core_instance_arn alone, so that the services can use the broker before the host changes its role."
  default     = ""
}

variable "interim_mode" {
  type        = bool
  description = "Interim arrangement and rollback: the Core host role also holds the workloads' S3 policies."
  default     = false
}

variable "role_paths" {
  type        = map(string)
  description = "Optional IAM path of each kind of role: core_api, ingestion, purger, core_host, management_only. A kind that is not listed is made at /."
  default     = {}

  validation {
    condition = alltrue([for kind in keys(var.role_paths) :
    contains(["core_api", "ingestion", "purger", "core_host", "management_only"], kind)])
    error_message = "role_paths takes core_api, ingestion, purger, core_host and management_only."
  }
}

variable "permissions_boundaries" {
  type        = map(string)
  description = "Optional permissions boundary ARN of each kind of role, with the keys of role_paths."
  default     = {}

  validation {
    condition = alltrue([for kind in keys(var.permissions_boundaries) :
    contains(["core_api", "ingestion", "purger", "core_host", "management_only"], kind)])
    error_message = "permissions_boundaries takes core_api, ingestion, purger, core_host and management_only."
  }
}

variable "instance_profile_path" {
  type        = string
  description = "IAM path of the instance profiles."
  default     = "/"
}

variable "tags" {
  type        = map(string)
  description = "Common tags applied to created resources."
  default     = {}
}
