# Identities of spec 019. The Core host keeps only management and may assume the workloads'
# roles; each workload's role can do that workload's work on the deployment's own prefix and
# nothing else; the Portal and Web hosts get roles that only manage them. No role here can
# touch a backup bucket. The policies are the JSON files in policies/, which the tests and the
# IAM policy simulator read as well. Attaching a profile to an instance, and the instance's
# metadata options, are cutover steps (../README.md): this creates identities and changes no
# running instance. An account that only lets roles be made under certain IAM paths and with
# permissions boundaries gets them through role_paths and permissions_boundaries.
terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

data "aws_partition" "current" {}
data "aws_caller_identity" "current" {}

locals {
  partition   = data.aws_partition.current.partition
  prefix_path = trim(var.object_prefix, "/")
  bucket_arn  = "arn:${local.partition}:s3:::${var.data_bucket_name}"
  values = {
    bucket_arn  = local.bucket_arn
    object_arn  = local.prefix_path != "" ? "${local.bucket_arn}/${local.prefix_path}/*" : "${local.bucket_arn}/*"
    list_prefix = local.prefix_path != "" ? "${local.prefix_path}/*" : "*"
  }
  ssm_core_arn = "arn:${local.partition}:iam::aws:policy/AmazonSSMManagedInstanceCore"
  backup_arns = flatten([
    for name in var.backup_bucket_names : [
      "arn:${local.partition}:s3:::${name}",
      "arn:${local.partition}:s3:::${name}/*",
    ]
  ])
  workload_policies = {
    core_api  = templatefile("${path.module}/policies/core-api.json", local.values)
    ingestion = templatefile("${path.module}/policies/ingestion.json", local.values)
    purger    = templatefile("${path.module}/policies/storage-purger.json", local.values)
  }
  workload_names = {
    core_api  = "core-api"
    ingestion = "core-ingestion"
    purger    = "storage-purger"
  }
  kms_actions = {
    core_api  = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"]
    ingestion = ["kms:Decrypt"]
  }
  all_roles = concat(
    [aws_iam_role.core_host.id],
    [for role in aws_iam_role.workload : role.id],
    [for role in aws_iam_role.management_only : role.id],
  )
}

data "aws_iam_policy_document" "ec2_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

# Only the Core host's role may assume a workload's role; with core_instance_arn, only from
# the credentials of that one instance. During a cutover the role that the Core host still has
# may assume them too (transition_role_arn), and then only from that instance.
data "aws_iam_policy_document" "workload_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "AWS"
      identifiers = compact([aws_iam_role.core_host.arn, var.transition_role_arn])
    }
    dynamic "condition" {
      for_each = var.core_instance_arn != "" ? [var.core_instance_arn] : []
      content {
        test     = "ArnEquals"
        variable = "ec2:SourceInstanceARN"
        values   = [condition.value]
      }
    }
  }
}

# ---------------------------------------------------------------------------------- workloads
resource "aws_iam_role" "workload" {
  for_each             = local.workload_names
  name                 = "${var.name_prefix}-${each.value}"
  path                 = lookup(var.role_paths, each.key, "/")
  permissions_boundary = lookup(var.permissions_boundaries, each.key, null)
  assume_role_policy   = data.aws_iam_policy_document.workload_trust.json
  max_session_duration = 3600
  tags                 = var.tags

  lifecycle {
    precondition {
      condition     = var.transition_role_arn == "" || var.core_instance_arn != ""
      error_message = "transition_role_arn needs core_instance_arn: other hosts may hold that role too."
    }
  }
}

resource "aws_iam_role_policy" "workload" {
  for_each = local.workload_names
  name     = "object-store"
  role     = aws_iam_role.workload[each.key].id
  policy   = local.workload_policies[each.key]
}

resource "aws_iam_role_policy" "workload_key" {
  for_each = { for key, actions in local.kms_actions : key => actions if var.kms_key_arn != "" }
  name     = "object-key"
  role     = aws_iam_role.workload[each.key].id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = each.value, Resource = var.kms_key_arn }]
  })
}

# The roles that owners make for this deployment in their own AWS accounts (spec 009, FR-022):
# the API may ask for any of them, with an external ID, and for no role of this account.
resource "aws_iam_role_policy" "owners_aws_accounts" {
  count = var.connect_owner_accounts ? 1 : 0
  name  = "owners-aws-accounts"
  role  = aws_iam_role.workload["core_api"].id
  policy = templatefile("${path.module}/policies/owners-aws-accounts.json", {
    partition  = local.partition
    account_id = data.aws_caller_identity.current.account_id
  })
}

# ------------------------------------------------------------------------------------- hosts
resource "aws_iam_role" "core_host" {
  name                 = "${var.name_prefix}-core-host"
  path                 = lookup(var.role_paths, "core_host", "/")
  permissions_boundary = lookup(var.permissions_boundaries, "core_host", null)
  assume_role_policy   = data.aws_iam_policy_document.ec2_trust.json
  tags                 = var.tags
}

resource "aws_iam_role_policy" "core_host_assume" {
  name = "workload-broker"
  role = aws_iam_role.core_host.id
  policy = templatefile("${path.module}/policies/core-host.json", {
    core_api_role_arn  = aws_iam_role.workload["core_api"].arn
    ingestion_role_arn = aws_iam_role.workload["ingestion"].arn
    purger_role_arn    = aws_iam_role.workload["purger"].arn
  })
}

# The host reads and writes no customer file itself, whatever else is attached to it.
resource "aws_iam_role_policy" "core_host_no_data" {
  count  = var.interim_mode ? 0 : 1
  name   = "no-data"
  role   = aws_iam_role.core_host.id
  policy = templatefile("${path.module}/policies/no-data.json", local.values)
}

# Interim mode and its rollback: the API and the ingestion worker take the host role's
# credentials from the metadata service again, so the host role holds their policies.
resource "aws_iam_role_policy" "core_host_interim" {
  for_each = { for key, value in local.workload_names : key => value if var.interim_mode }
  name     = "interim-${each.value}"
  role     = aws_iam_role.core_host.id
  policy   = local.workload_policies[each.key]
}

resource "aws_iam_role_policy_attachment" "core_host_ssm" {
  role       = aws_iam_role.core_host.name
  policy_arn = local.ssm_core_arn
}

resource "aws_iam_role_policy_attachment" "core_host_extra" {
  for_each   = toset(var.core_host_extra_policy_arns)
  role       = aws_iam_role.core_host.name
  policy_arn = each.value
}

resource "aws_iam_instance_profile" "core_host" {
  name = "${var.name_prefix}-core-host"
  path = var.instance_profile_path
  role = aws_iam_role.core_host.name
  tags = var.tags
}

resource "aws_iam_role" "management_only" {
  for_each             = toset(var.management_only_hosts)
  name                 = "${var.name_prefix}-${each.key}-host"
  path                 = lookup(var.role_paths, "management_only", "/")
  permissions_boundary = lookup(var.permissions_boundaries, "management_only", null)
  assume_role_policy   = data.aws_iam_policy_document.ec2_trust.json
  tags                 = var.tags
}

resource "aws_iam_role_policy" "management_only" {
  for_each = aws_iam_role.management_only
  name     = "no-data"
  role     = each.value.id
  policy   = templatefile("${path.module}/policies/no-data.json", local.values)
}

resource "aws_iam_role_policy_attachment" "management_only_ssm" {
  for_each   = aws_iam_role.management_only
  role       = each.value.name
  policy_arn = local.ssm_core_arn
}

resource "aws_iam_instance_profile" "management_only" {
  for_each = aws_iam_role.management_only
  name     = "${var.name_prefix}-${each.key}-host"
  path     = var.instance_profile_path
  role     = each.value.name
  tags     = var.tags
}

# ------------------------------------------------------------------------------------ backups
resource "aws_iam_role_policy" "never_the_backups" {
  count = length(local.backup_arns) > 0 ? length(local.all_roles) : 0
  name  = "never-the-backups"
  role  = local.all_roles[count.index]
  policy = templatefile("${path.module}/policies/never-backups.json.tftpl", {
    backup_resources = jsonencode(local.backup_arns)
  })
}
