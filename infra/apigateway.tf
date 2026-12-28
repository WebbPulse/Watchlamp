locals {
  identity_audience = "${local.prefix}-api"

  api_key_prefixes = ["wpk_"]

  api_key_authorizer = var.identity_issuer == null || local.identity_jwt_gate_enforced ? null : "api_key"

  tenant_route = { integration = "api", require_identity_jwt = true, authorizer = local.api_key_authorizer }

  person_route_pattern = "^[A-Z]+ /v1/(api-keys|org)(/|$)"
}

module "api" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/http-api"
  version = "2.106.0"

  name = "${local.prefix}-api"

  integrations = {
    api = module.api_lambda.http_api_integration
  }

  default_integration = null

  routes = { for key, route in merge({
    "GET /health" = { integration = "api", authorization_type = "NONE" }
    "GET /"       = { integration = "api" }

    "ANY /api/auth/{proxy+}" = { integration = "api" }

    "GET /v1/monitors"                      = local.tenant_route
    "POST /v1/monitors"                     = local.tenant_route
    "GET /v1/monitors/{monitor_id}"         = local.tenant_route
    "PATCH /v1/monitors/{monitor_id}"       = local.tenant_route
    "DELETE /v1/monitors/{monitor_id}"      = local.tenant_route
    "GET /v1/monitors/{monitor_id}/results" = local.tenant_route
    "GET /v1/monitors/{monitor_id}/uptime"  = local.tenant_route

    "GET /v1/incidents"                          = local.tenant_route
    "POST /v1/incidents"                         = local.tenant_route
    "GET /v1/incidents/{incident_id}"            = local.tenant_route
    "GET /v1/incidents/{incident_id}/updates"    = local.tenant_route
    "POST /v1/incidents/{incident_id}/updates"   = local.tenant_route
    "GET /v1/incidents/{incident_id}/deliveries" = local.tenant_route

    "GET /v1/maintenance"                     = local.tenant_route
    "POST /v1/maintenance"                    = local.tenant_route
    "GET /v1/maintenance/{maintenance_id}"    = local.tenant_route
    "PATCH /v1/maintenance/{maintenance_id}"  = local.tenant_route
    "DELETE /v1/maintenance/{maintenance_id}" = local.tenant_route

    "GET /v1/status-pages"              = local.tenant_route
    "POST /v1/status-pages"             = local.tenant_route
    "GET /v1/status-pages/{page_id}"    = local.tenant_route
    "PATCH /v1/status-pages/{page_id}"  = local.tenant_route
    "DELETE /v1/status-pages/{page_id}" = local.tenant_route

    "POST /v1/api-keys"                 = local.tenant_route
    "GET /v1/api-keys"                  = local.tenant_route
    "POST /v1/api-keys/{key_id}/rotate" = local.tenant_route
    "DELETE /v1/api-keys/{key_id}"      = local.tenant_route

    "GET /v1/org/memberships" = local.tenant_route
    "POST /v1/org/switch"     = local.tenant_route

    "GET /v1/org/members"              = local.tenant_route
    "PATCH /v1/org/members/{user_id}"  = local.tenant_route
    "DELETE /v1/org/members/{user_id}" = local.tenant_route

    "GET /v1/org/invites"                     = local.tenant_route
    "POST /v1/org/invites"                    = local.tenant_route
    "POST /v1/org/invites/accept"             = local.tenant_route
    "POST /v1/org/invites/{invite_id}/resend" = local.tenant_route
    "DELETE /v1/org/invites/{invite_id}"      = local.tenant_route

    "GET /v1/alert-sinks"              = local.tenant_route
    "POST /v1/alert-sinks"             = local.tenant_route
    "GET /v1/alert-sinks/{sink_id}"    = local.tenant_route
    "PATCH /v1/alert-sinks/{sink_id}"  = local.tenant_route
    "DELETE /v1/alert-sinks/{sink_id}" = local.tenant_route

    "POST /v1/alert-sinks/{sink_id}/recipients/resend" = local.tenant_route
    "POST /v1/alert-sinks/{sink_id}/test"              = local.tenant_route

    "GET /v1/email-confirmations"  = { integration = "api" }
    "POST /v1/email-confirmations" = { integration = "api" }

    "GET /v1/email-unsubscribes"            = { integration = "api" }
    "POST /v1/email-unsubscribes"           = { integration = "api" }
    "GET /v1/email-unsubscribes/one-click"  = { integration = "api" }
    "POST /v1/email-unsubscribes/one-click" = { integration = "api" }

    "POST /v1/integrations/linear/install"              = local.tenant_route
    "POST /v1/integrations/linear/complete"             = local.tenant_route
    "GET /v1/integrations/linear/sinks/{sink_id}/teams" = local.tenant_route
    "GET /v1/integrations/linear/callback"              = { integration = "api" }
  }, local.e2e_target_routes) : key => merge(route, can(regex(local.person_route_pattern, key)) ? { authorizer = null } : {}) }

  authorizer_id = local.staging_gate_enabled ? module.staging_access_gate[0].http_api_authorizer_id : null

  identity_jwt = var.identity_issuer == null || local.identity_jwt_gate_enforced ? null : {
    issuer   = var.identity_issuer
    audience = local.identity_audience

    api_key_prefixes    = local.api_key_prefixes
    signing_public_keys = module.identity.signing_public_keys_pem
  }

  lambda_authorizers = {
    for name in local.api_key_authorizer[*] : name => {
      identity           = true
      identity_sources   = ["$request.header.Authorization"]
      result_ttl_seconds = 0
    }
  }

  identity_jwt_depends_on = [module.api_lambda.alias_arn, module.api_lambda.version]

  throttling_burst_limit = 200
  throttling_rate_limit  = 100

  access_log_retention_days = 7

  lambda_permission_statement_id = "AllowAPIGatewayInvoke"

  domain_name                  = local.api_host
  certificate_arn              = module.api_certificate.certificate_arn
  zone_id                      = local.environment_zone_id
  dns_record_enabled           = true
  disable_execute_api_endpoint = true

  access_log_format = {
    requestId               = "$context.requestId"
    ip                      = "$context.identity.sourceIp"
    requestTime             = "$context.requestTime"
    httpMethod              = "$context.httpMethod"
    routeKey                = "$context.routeKey"
    status                  = "$context.status"
    responseLength          = "$context.responseLength"
    integrationErrorMessage = "$context.integrationErrorMessage"
    integrationLatency      = "$context.integrationLatency"
  }

  cors_configuration = {
    allow_origins = local.frontend_urls
    allow_methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
    allow_headers = [
      "Accept",
      "Accept-Language",
      "Authorization",
      "Content-Language",
      "Content-Type",
      "Origin",
      "X-Request-ID",
      "X-Retry-Attempt",
    ]
    expose_headers    = ["Retry-After"]
    allow_credentials = true
    max_age           = 86400
  }
}
