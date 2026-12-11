locals {
  identity_api_host           = trimprefix(module.api.api_endpoint, "https://")
  identity_issuer             = "https://${local.identity_api_host}/api/auth"
  identity_registrable_domain = local.identity_api_host

  identity_api_environment = merge(module.identity.identity_environment, {
    IDENTITY_ENVIRONMENT             = var.environment
    IDENTITY_PRODUCT_NAME            = "Watchlamp"
    IDENTITY_RP_NAME                 = "Watchlamp"
    IDENTITY_FRONTEND_BASE_URL       = module.dashboard.frontend_url
    IDENTITY_EPHEMERAL_USERS_ENABLED = tostring(var.environment != "production")
  })
}

module "identity" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/identity"
  version = "2.65.0"

  name_prefix        = local.prefix
  issuer             = local.identity_issuer
  audience           = local.identity_audience
  registrable_domain = local.identity_registrable_domain

  identity_role_name   = module.api_lambda.role_name
  identity_role_arn    = module.api_lambda.role_arn
  attach_role_policies = true

  enable_mfa_encryption_key = false

  point_in_time_recovery = true
  deletion_protection    = var.environment == "production"

  name_tag = true
}
