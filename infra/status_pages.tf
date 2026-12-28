locals {
  status_page_domain_enabled = var.status_page_domain != null
  status_page_zone_id        = local.environment_zone_id

  status_page_pending_enabled = length(var.status_page_pending_custom_domains) > 0

  status_page_wildcard = local.status_page_domain_enabled ? "*.${var.status_page_domain}" : null

  status_page_aliases = local.status_page_domain_enabled ? concat([local.status_page_wildcard], var.status_page_custom_domains) : []

  status_page_api_environment = merge(
    {
      STATUS_DOMAIN        = var.status_page_domain == null ? "" : var.status_page_domain
      STATUS_HOSTS_KVS_ARN = aws_cloudfront_key_value_store.status_hosts.arn
    },
    local.status_page_domain_enabled ? { STATUS_CERTIFICATE_ARN = module.status_page_certificate.certificate_arn } : {},
    local.status_page_pending_enabled ? { STATUS_PENDING_CERTIFICATE_ARN = module.status_page_pending_certificate.certificate_arn } : {},
  )

  status_certificate_arns = concat(
    local.status_page_domain_enabled ? [module.status_page_certificate.certificate_arn] : [],
    local.status_page_pending_enabled ? [module.status_page_pending_certificate.certificate_arn] : [],
  )

  status_hosts_writer_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "StatusHostRoutes"
        Effect = "Allow"
        Action = [
          "cloudfront-keyvaluestore:DescribeKeyValueStore",
          "cloudfront-keyvaluestore:UpdateKeys",
        ]
        Resource = [aws_cloudfront_key_value_store.status_hosts.arn]
      },
    ]
  })
}

resource "aws_cloudfront_key_value_store" "status_hosts" {
  name    = "${local.prefix}-status-hosts"
  comment = "Status page hostname to page id, written by the API and read by the status host router"
}

resource "aws_cloudfront_function" "status_host_router" {
  name    = "${local.prefix}-status-host-router"
  runtime = "cloudfront-js-2.0"
  comment = "Routes each status page hostname to its own status.json"
  publish = true
  code    = file("${path.module}/functions/status-host-router/index.js")

  key_value_store_associations = [aws_cloudfront_key_value_store.status_hosts.arn]
}

module "status_page_certificate" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/acm-certificate"
  version = "2.106.0"

  providers = {
    aws         = aws.use1
    aws.records = aws
  }

  enabled                   = local.status_page_domain_enabled
  domain_name               = coalesce(local.status_page_wildcard, "*.status.invalid")
  subject_alternative_names = var.status_page_custom_domains
  zone_id                   = local.status_page_zone_id
  validation_record_domains = local.status_page_domain_enabled ? [local.status_page_wildcard] : []
}

module "status_page_pending_certificate" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/acm-certificate"
  version = "2.106.0"

  providers = {
    aws         = aws.use1
    aws.records = aws
  }

  enabled                   = local.status_page_pending_enabled
  domain_name               = try(var.status_page_pending_custom_domains[0], "pending.status.invalid")
  subject_alternative_names = slice(var.status_page_pending_custom_domains, min(1, length(var.status_page_pending_custom_domains)), length(var.status_page_pending_custom_domains))
  validation_record_domains = []
  wait_for_validation       = false
}

moved {
  from = aws_acm_certificate.status_pages
  to   = module.status_page_certificate.aws_acm_certificate.this
}

moved {
  from = aws_route53_record.status_page_certificate_validation
  to   = module.status_page_certificate.aws_route53_record.validation
}

moved {
  from = aws_acm_certificate_validation.status_pages
  to   = module.status_page_certificate.aws_acm_certificate_validation.this
}

moved {
  from = aws_acm_certificate.status_pages_pending
  to   = module.status_page_pending_certificate.aws_acm_certificate.this
}

resource "aws_iam_role_policy" "api_status_hosts_writer" {
  name   = "status-hosts-writer"
  role   = module.api_lambda.role_name
  policy = local.status_hosts_writer_policy
}

resource "aws_iam_role_policy" "api_status_certificates_reader" {
  count = local.status_page_domain_enabled || local.status_page_pending_enabled ? 1 : 0

  name = "status-certificates-reader"
  role = module.api_lambda.role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "StatusPageCertificates"
        Effect   = "Allow"
        Action   = ["acm:DescribeCertificate"]
        Resource = local.status_certificate_arns
      },
    ]
  })
}
