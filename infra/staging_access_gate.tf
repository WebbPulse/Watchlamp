module "staging_access_gate" {
  count = local.staging_gate_count

  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/staging-access-gate"
  version = "2.104.0"

  name             = local.prefix
  cookie_domain    = local.dashboard_apex
  site_host        = local.dashboard_apex
  additional_hosts = [local.dashboard_host]
  allowed_emails   = var.staging_access_users

  viewer_request_handler_js = local.app_redirect_handler_js

  http_api_id       = module.api.api_id
  http_api_attached = true

  origin_verify_version = 2

  identity_jwt = local.identity_jwt_gate_enforced ? {
    issuer   = var.identity_issuer
    audience = local.identity_audience

    api_key_prefixes    = local.api_key_prefixes
    signing_public_keys = module.identity.signing_public_keys_pem
  } : null

  identity_jwt_route_keys = local.identity_jwt_gate_enforced ? module.api.identity_jwt_route_keys : []
}
