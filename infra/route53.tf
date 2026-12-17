locals {
  apex_zone_enabled = var.environment == "production"
  apex_zone_count   = local.apex_zone_enabled ? 1 : 0

  apex_zone_id = "Z01462541UQK6J7SFITT6"

  staging_zone_enabled = var.environment == "staging"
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
  version = "2.52.0"

  providers = {
    aws        = aws
    aws.parent = aws.parent_dns
  }

  enabled        = local.staging_zone_enabled
  zone_name      = "staging.${var.domain_name}"
  delegate       = local.staging_zone_enabled
  parent_zone_id = var.parent_route53_zone_id
}
