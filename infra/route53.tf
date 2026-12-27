locals {
  apex_zone_enabled = var.environment == "production"
  apex_zone_count   = local.apex_zone_enabled ? 1 : 0

  apex_zone_id = "Z01462541UQK6J7SFITT6"

  staging_zone_enabled = var.environment == "staging"

  environment_domain  = local.apex_zone_enabled ? var.domain_name : "staging.${var.domain_name}"
  environment_zone_id = local.apex_zone_enabled ? one(aws_route53_zone.apex[*].zone_id) : module.staging_dns.zone_id

  dashboard_host     = "app.${local.environment_domain}"
  dashboard_apex     = local.environment_domain
  dashboard_hosts    = [local.dashboard_apex, local.dashboard_host]
  dashboard_dns_keys = { app = local.dashboard_host, apex = local.dashboard_apex }
  api_host           = "api.${local.environment_domain}"

  app_redirect_handler_js = file("${path.module}/functions/app-redirect/app-handler.js")
}

import {
  for_each = local.apex_zone_enabled ? toset([local.apex_zone_id]) : toset([])

  to = aws_route53_zone.apex[0]
  id = each.value
}

resource "aws_route53_zone" "apex" {
  count = local.apex_zone_count

  name    = var.domain_name
  comment = "HostedZone created by Route53 Registrar"
}

module "staging_dns" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/staging-dns"
  version = "2.106.0"

  providers = {
    aws        = aws
    aws.parent = aws.parent_dns
  }

  enabled        = local.staging_zone_enabled
  zone_name      = "staging.${var.domain_name}"
  delegate       = local.staging_zone_enabled
  parent_zone_id = var.parent_route53_zone_id
}

module "dashboard_certificate" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/acm-certificate"
  version = "2.106.0"

  providers = {
    aws         = aws.use1
    aws.records = aws
  }

  enabled                   = true
  domain_name               = local.dashboard_apex
  subject_alternative_names = [local.dashboard_host]
  zone_id                   = local.environment_zone_id
}

module "api_certificate" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/acm-certificate"
  version = "2.106.0"

  providers = {
    aws         = aws
    aws.records = aws
  }

  enabled     = true
  domain_name = local.api_host
  zone_id     = local.environment_zone_id
}
