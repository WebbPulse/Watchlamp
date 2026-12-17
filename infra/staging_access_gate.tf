module "staging_access_gate" {
  count = local.staging_gate_count

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/staging-access-gate"
  version = "2.70.0"

  name             = local.prefix
  cookie_domain    = local.environment_domain
  site_host        = local.dashboard_hosts[0]
  additional_hosts = slice(local.dashboard_hosts, 1, length(local.dashboard_hosts))
  allowed_emails   = var.staging_access_users
  invite_login_url = "https://${local.dashboard_hosts[0]}/"

  http_api_id       = module.api.api_id
  http_api_attached = true

  identity_jwt = local.identity_jwt_gate_enforced ? {
    issuer   = var.identity_issuer
    audience = local.identity_audience
  } : null

  identity_jwt_route_keys = local.identity_jwt_gate_enforced ? module.api.identity_jwt_route_keys : []
}
