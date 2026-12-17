module "staging_access_gate" {
  count = local.staging_gate_count

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/staging-access-gate"
  version = "2.70.0"

  name             = local.prefix
  cookie_domain    = module.dashboard.distribution_domain_name
  site_host        = module.dashboard.distribution_domain_name
  allowed_emails   = var.staging_access_users
  invite_login_url = module.dashboard.frontend_url

  http_api_id       = module.api.api_id
  http_api_attached = true

  identity_jwt = local.identity_jwt_gate_enforced ? {
    issuer   = var.identity_issuer
    audience = local.identity_audience
  } : null

  identity_jwt_route_keys = local.identity_jwt_gate_enforced ? module.api.identity_jwt_route_keys : []
}
