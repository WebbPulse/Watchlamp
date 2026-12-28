module "dashboard" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/spa-frontend"
  version = "2.106.0"

  name = "${local.prefix}-dashboard"

  cache_mode            = "forwarded_values"
  error_caching_min_ttl = 10

  index_cache_mode     = "policies"
  index_cache_policies = { cache_policy_id = "658327ea-f89d-4fab-a63d-7e88639e58f6" }

  security_headers = {
    content_security_policy = {
      mode        = "enforce"
      connect_src = [local.api_public_url]
    }
  }

  aliases             = local.dashboard_hosts
  acm_certificate_arn = module.dashboard_certificate.certificate_arn

  viewer_request_function_arn = one(aws_cloudfront_function.app_redirect[*].arn)
  access_gate                 = local.staging_gate_enabled ? module.staging_access_gate[0].spa_frontend_access_gate : null

  create_dns_records  = true
  create_aaaa_records = true
  zone_id             = local.environment_zone_id
  dns_records         = local.dashboard_dns_keys
}

module "status_page" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/spa-frontend"
  version = "2.106.0"

  name = "${local.prefix}-status-page"

  cache_mode            = "forwarded_values"
  error_caching_min_ttl = 10

  index_cache_mode     = "policies"
  index_cache_policies = { cache_policy_id = "658327ea-f89d-4fab-a63d-7e88639e58f6" }

  security_headers = {
    content_security_policy = {
      mode = "enforce"
    }
  }

  aliases                  = local.status_page_aliases
  acm_certificate_arn      = module.status_page_certificate.certificate_arn
  spa_fallback_error_codes = []

  missing_objects_return_404 = true

  viewer_request_function_arn = aws_cloudfront_function.status_host_router.arn

  create_dns_records = local.status_page_domain_enabled
  zone_id            = local.status_page_zone_id
  dns_records        = local.status_page_domain_enabled ? { wildcard = local.status_page_wildcard } : {}
}

resource "aws_cloudfront_function" "app_redirect" {
  count = local.staging_gate_enabled ? 0 : 1

  name    = "${local.prefix}-app-redirect"
  runtime = "cloudfront-js-2.0"
  comment = "Redirects app.<env domain> to the dashboard on the environment apex"
  publish = true
  code    = join("\n", [local.app_redirect_handler_js, file("${path.module}/functions/app-redirect/handler.js")])
}
