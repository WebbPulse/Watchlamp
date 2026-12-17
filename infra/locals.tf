locals {
  project = "watchlamp"

  prefix = "${local.project}-${var.environment}"

  common_tags = {
    Project     = local.project
    Environment = var.environment
    ManagedBy   = "terraform"
  }

  github_repository_subject = "repo:WebbPulse@185014056/Watchlamp@1489550415"

  api_connect_src = "https://*.execute-api.${var.aws_region}.amazonaws.com"

  frontend_urls = [module.dashboard.frontend_url, "https://${module.dashboard.distribution_domain_name}"]

  staging_gate_enabled = var.environment == "staging" && var.staging_access_gate
  staging_gate_count   = local.staging_gate_enabled ? 1 : 0

  identity_jwt_gate_enforced = local.staging_gate_enabled && var.identity_issuer != null
}
