terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

locals {
  prefix_path = trim(var.object_prefix, "/")
  object_arn  = local.prefix_path != "" ? "${aws_s3_bucket.durable_storage.arn}/${local.prefix_path}/*" : "${aws_s3_bucket.durable_storage.arn}/*"
  list_prefix = local.prefix_path != "" ? "${local.prefix_path}/*" : "*"
}

resource "aws_s3_bucket" "durable_storage" {
  bucket        = var.bucket_name
  force_destroy = false
  tags          = var.tags
}

resource "aws_s3_bucket_ownership_controls" "durable_storage" {
  bucket = aws_s3_bucket.durable_storage.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "durable_storage" {
  bucket = aws_s3_bucket.durable_storage.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "durable_storage" {
  bucket = aws_s3_bucket.durable_storage.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "durable_storage" {
  bucket = aws_s3_bucket.durable_storage.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = var.kms_key_arn != "" ? "aws:kms" : "AES256"
      kms_master_key_id = var.kms_key_arn != "" ? var.kms_key_arn : null
    }
    bucket_key_enabled = var.kms_key_arn != ""
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "durable_storage" {
  bucket = aws_s3_bucket.durable_storage.id

  rule {
    id     = "noncurrent-version-and-abort-mpu"
    status = "Enabled"

    filter {}

    abort_incomplete_multipart_upload {
      days_after_initiation = var.abort_incomplete_multipart_days
    }

    noncurrent_version_expiration {
      noncurrent_days = var.noncurrent_version_retention_days
    }

    expiration {
      expired_object_delete_marker = true
    }
  }
}

data "aws_iam_policy_document" "tls_only" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    resources = [
      aws_s3_bucket.durable_storage.arn,
      "${aws_s3_bucket.durable_storage.arn}/*",
    ]

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "tls_only" {
  bucket = aws_s3_bucket.durable_storage.id
  policy = data.aws_iam_policy_document.tls_only.json

  depends_on = [aws_s3_bucket_public_access_block.durable_storage]
}

resource "aws_s3_bucket_logging" "durable_storage" {
  count = var.access_log_bucket_name != "" ? 1 : 0

  bucket        = aws_s3_bucket.durable_storage.id
  target_bucket = var.access_log_bucket_name
  target_prefix = var.access_log_prefix
}

data "aws_iam_policy_document" "workload_access" {
  statement {
    sid    = "BucketHealthAndList"
    effect = "Allow"
    actions = [
      "s3:ListBucket",
      "s3:ListBucketVersions",
    ]
    resources = [aws_s3_bucket.durable_storage.arn]
  }

  statement {
    sid    = "ObjectReadWriteDelete"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:GetObjectVersion",
      "s3:PutObject",
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
      "s3:AbortMultipartUpload",
    ]
    resources = [local.object_arn]
  }

  dynamic "statement" {
    for_each = var.kms_key_arn != "" ? [1] : []
    content {
      sid    = "KMSDataKeyAccess"
      effect = "Allow"
      actions = [
        "kms:Encrypt",
        "kms:Decrypt",
        "kms:GenerateDataKey",
        "kms:DescribeKey",
      ]
      resources = [var.kms_key_arn]
    }
  }
}

resource "aws_iam_policy" "workload_access" {
  name        = "${var.name_prefix}-durable-storage"
  description = "Least-privilege S3 access for Project David Core durable file storage."
  policy      = data.aws_iam_policy_document.workload_access.json
  tags        = var.tags
}

resource "aws_cloudwatch_metric_alarm" "s3_5xx_errors" {
  count = var.enable_request_metrics_and_alarms ? 1 : 0

  alarm_name          = "${var.name_prefix}-durable-storage-5xx"
  alarm_description   = "Durable S3 storage returned 5xx errors."
  namespace           = "AWS/S3"
  metric_name         = "5xxErrors"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  dimensions = {
    BucketName = aws_s3_bucket.durable_storage.bucket
    FilterId   = "EntireBucket"
  }

  alarm_actions = var.alarm_topic_arn != "" ? [var.alarm_topic_arn] : []
  tags          = var.tags
}

resource "aws_s3_bucket_metric" "entire_bucket" {
  count = var.enable_request_metrics_and_alarms ? 1 : 0

  bucket = aws_s3_bucket.durable_storage.id
  name   = "EntireBucket"
}
