locals {
  status_page_domain_enabled = var.status_page_domain != null
  status_page_zone_id        = one(aws_route53_zone.apex[*].zone_id)

  status_page_wildcard = local.status_page_domain_enabled ? "*.${var.status_page_domain}" : null

  status_page_aliases = local.status_page_domain_enabled ? concat([local.status_page_wildcard], var.status_page_custom_domains) : []

  status_page_own_validations = local.status_page_domain_enabled ? {
    for option in aws_acm_certificate.status_pages[0].domain_validation_options :
    option.domain_name => option
    if option.domain_name == local.status_page_wildcard
  } : {}

  status_page_api_environment = {
    STATUS_DOMAIN        = var.status_page_domain == null ? "" : var.status_page_domain
    STATUS_HOSTS_KVS_ARN = aws_cloudfront_key_value_store.status_hosts.arn
  }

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

resource "aws_acm_certificate" "status_pages" {
  count    = local.status_page_domain_enabled ? 1 : 0
  provider = aws.use1

  domain_name               = local.status_page_wildcard
  subject_alternative_names = var.status_page_custom_domains
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true

    precondition {
      condition     = local.status_page_zone_id != null
      error_message = "status_page_domain needs this environment's hosted zone for certificate validation and DNS; only production holds one until PLAT-294 delegates staging."
    }
  }
}

resource "aws_route53_record" "status_page_certificate_validation" {
  for_each = local.status_page_own_validations

  zone_id         = local.status_page_zone_id
  name            = each.value.resource_record_name
  type            = each.value.resource_record_type
  ttl             = 60
  records         = [each.value.resource_record_value]
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "status_pages" {
  count    = local.status_page_domain_enabled ? 1 : 0
  provider = aws.use1

  certificate_arn = aws_acm_certificate.status_pages[0].arn

  depends_on = [aws_route53_record.status_page_certificate_validation]
}

resource "aws_acm_certificate" "status_pages_pending" {
  count    = length(var.status_page_pending_custom_domains) > 0 ? 1 : 0
  provider = aws.use1

  domain_name               = var.status_page_pending_custom_domains[0]
  subject_alternative_names = slice(var.status_page_pending_custom_domains, 1, length(var.status_page_pending_custom_domains))
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_iam_role_policy" "api_status_hosts_writer" {
  name   = "status-hosts-writer"
  role   = module.api_lambda.role_name
  policy = local.status_hosts_writer_policy
}
