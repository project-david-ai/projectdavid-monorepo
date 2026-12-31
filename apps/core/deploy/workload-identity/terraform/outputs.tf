output "core_api_role_arn" {
  description = "workloads.core-api.role_arn of the broker's configuration, and MCP_AWS_PRINCIPAL_ARN."
  value       = aws_iam_role.workload["core_api"].arn
}

output "ingestion_role_arn" {
  description = "workloads.ingestion.role_arn of the broker's configuration."
  value       = aws_iam_role.workload["ingestion"].arn
}

output "purger_role_arn" {
  description = "purge.role_arn of the broker's configuration."
  value       = aws_iam_role.workload["purger"].arn
}

output "core_host_instance_profile" {
  description = "Instance profile for the Core host."
  value       = aws_iam_instance_profile.core_host.name
}

output "management_only_instance_profiles" {
  description = "Instance profiles for the management-only hosts, by name."
  value       = { for name, profile in aws_iam_instance_profile.management_only : name => profile.name }
}
