output "aws_account_id" {
  description = "AWS account ID Terraform is deploying into"
  value       = data.aws_caller_identity.current.account_id
}

output "aws_region" {
  description = "AWS region being deployed to"
  value       = data.aws_region.current.region
}

output "api_url" {
  description = "Base URL of the HTTP API"
  value       = module.api.api_url
}

output "api_id" {
  description = "ID of the HTTP API, read by the deployed e2e suite as E2E_API_ID"
  value       = module.api.api_id
}

output "api_access_log_group" {
  description = "Name of the HTTP API access log group, read by the deployed e2e suite as E2E_ACCESS_LOG_GROUP"
  value       = module.api.access_log_group_name
}

output "api_function_name" {
  description = "Name of the API Lambda function, used by the deploy workflow to publish code"
  value       = module.api_lambda.function_name
}

output "api_alias_name" {
  description = "Alias the deploy workflow moves to each newly published API version"
  value       = module.api_lambda.alias_name
}

output "dynamodb_table_names" {
  description = "Short table key to full DynamoDB table name"
  value       = module.dynamodb.table_names
}

output "event_bus_name" {
  description = "Name of the Watchlamp EventBridge bus"
  value       = aws_cloudwatch_event_bus.main.name
}

output "dashboard_url" {
  description = "Public URL of the dashboard frontend"
  value       = module.dashboard.frontend_url
}

output "dashboard_bucket_name" {
  description = "S3 bucket the dashboard deploy syncs into"
  value       = module.dashboard.bucket_name
}

output "dashboard_distribution_id" {
  description = "CloudFront distribution ID of the dashboard, invalidated after each deploy"
  value       = module.dashboard.distribution_id
}

output "status_page_url" {
  description = "Public URL of the status page frontend"
  value       = module.status_page.frontend_url
}

output "status_page_bucket_name" {
  description = "S3 bucket the status page deploy syncs into"
  value       = module.status_page.bucket_name
}

output "status_page_distribution_id" {
  description = "CloudFront distribution ID of the status page, invalidated after each deploy"
  value       = module.status_page.distribution_id
}

output "github_actions_role_arn" {
  description = "Role the staging and production GitHub Environments assume to deploy, the value of AWS_DEPLOY_ROLE_ARN"
  value       = module.github_actions_role.role_arn
}

output "github_actions_ci_role_arn" {
  description = "Read-only CodeArtifact role pull request CI assumes, the value of CI_AWS_ROLE_ARN"
  value       = module.github_actions_ci_role.role_arn
}

output "apex_zone_id" {
  description = "Hosted zone id of the apex domain, null outside production"
  value       = one(aws_route53_zone.apex[*].zone_id)
}

output "apex_zone_name_servers" {
  description = "Name servers of the apex hosted zone, null outside production"
  value       = one(aws_route53_zone.apex[*].name_servers)
}

output "identity_audience" {
  description = "The aud claim the gateway's JWT authorizer requires once identity_issuer is set. The issuer must stamp exactly this on the tenant tokens it mints for Watchlamp."
  value       = local.identity_audience
}

output "identity_issuer" {
  description = "The issuer Watchlamp's own identity function signs as and serves discovery under. identity_issuer in the env tfvars must be exactly this value, or the gateway would verify tokens against an issuer that never signs them."
  value       = module.identity.issuer

  precondition {
    condition     = var.identity_issuer == null || var.identity_issuer == local.identity_issuer
    error_message = "identity_issuer (${coalesce(var.identity_issuer, "null")}) must be byte-identical to the issuer the identity function signs as (${local.identity_issuer}), or every tenant token would fail the gateway's iss check."
  }
}

output "identity_signing_key_arns" {
  description = "ARNs of the KMS keys the identity function signs access tokens with, active signer first."
  value       = module.identity.signing_key_arns
}

output "identity_table_names" {
  description = "Physical names of the identity tables, keyed by logical name, the users table included."
  value       = merge(module.identity.table_names, module.identity_users.table_names)
}

output "identity_jwt_route_keys" {
  description = "Route keys that require a verified tenant token. Enforced at the gateway once identity_issuer is set, and by the app's claims dependency in every case."
  value       = module.api.identity_jwt_route_keys
}

output "identity_jwt_authorizer_id" {
  description = "Id of the gateway's JWT authorizer, null while identity_issuer is unset."
  value       = module.api.identity_jwt_authorizer_id
}

output "status_hosts_kvs_arn" {
  description = "CloudFront KeyValueStore mapping each status page hostname to its page id, the value of the API's STATUS_HOSTS_KVS_ARN"
  value       = aws_cloudfront_key_value_store.status_hosts.arn
}

output "status_page_api_environment" {
  description = "Environment variables the API needs to keep status page host routes current: STATUS_DOMAIN and STATUS_HOSTS_KVS_ARN"
  value       = local.status_page_api_environment
}

output "status_page_aliases" {
  description = "Alternate domain names the status page distribution serves: the status domain wildcard, then each validated custom domain"
  value       = local.status_page_aliases
}

output "status_page_pending_certificate_validation" {
  description = "DNS records each pending custom domain's tenant must publish before the domain can move to status_page_custom_domains, by hostname"
  value = {
    for option in module.status_page_pending_certificate.unvalidated_domain_validation_options :
    option.domain_name => {
      name  = option.resource_record_name
      type  = option.resource_record_type
      value = option.resource_record_value
    }
  }
}

output "stripe_price_lookup_keys" {
  description = "Lookup keys of Watchlamp's Stripe prices, by price key, for the API to resolve with find_price_id, or null while stripe_billing_enabled is false."
  value       = one(module.stripe_billing[*].price_lookup_keys)
}

output "stripe_meter_event_names" {
  description = "Event names the API sends Stripe meter events under, by meter key, or null while stripe_billing_enabled is false."
  value       = one(module.stripe_billing[*].meter_event_names)
}

output "stripe_webhook_secret_parameter_name" {
  description = "SSM SecureString the Stripe webhook signing secret is put in out of band, or null while stripe_billing_enabled is false."
  value       = var.stripe_billing_enabled ? local.stripe_webhook_secret_parameter_name : null
}

output "stripe_portal_configuration_id" {
  description = "Customer portal configuration the API passes when it creates portal sessions, or null while stripe_billing_enabled is false."
  value       = one(module.stripe_billing[*].portal_configuration_id)
}

output "staging_access_gate_hosted_ui" {
  description = "Cognito hosted UI base URL of the staging access gate (null when the gate is off)"
  value       = one(module.staging_access_gate[*].hosted_ui_domain)
}

output "staging_access_gate_user_pool_id" {
  description = "Cognito user pool id of the staging access gate (null when the gate is off)"
  value       = one(module.staging_access_gate[*].user_pool_id)
}

output "staging_access_gate_ssm_parameter_name" {
  description = "SSM SecureString holding the x-origin-verify value (null when the gate is off). Value for E2E_GATE_SSM_PARAMETER on the staging GitHub Environment; the suite reads it with decryption and never prints it."
  value       = one(module.staging_access_gate[*].origin_verify_ssm_parameter_name)
}

output "e2e_identity_route_keys" {
  description = "JSON array of the METHOD /path route keys the staging access gate requires an identity access token on (null when the gate is off). Value for E2E_IDENTITY_ROUTE_KEYS on the staging GitHub Environment, which Platform publishes; an empty array means the gate enforces no route."
  value       = length(module.staging_access_gate) == 0 ? null : jsonencode(module.staging_access_gate[0].identity_jwt_route_keys)
}

output "e2e_gate_signing_key_ssm_parameter_name" {
  description = "SSM SecureString holding the gate's CloudFront cookie signing key, set as the E2E_GATE_SIGNING_KEY_SSM_PARAMETER environment variable. Null when the gate is off"
  value       = one(module.staging_access_gate[*].signing_key_ssm_parameter_name)
}

output "e2e_gate_key_pair_id" {
  description = "CloudFront public key id the gate trusts, set as the E2E_GATE_KEY_PAIR_ID environment variable. Null when the gate is off"
  value       = one(module.staging_access_gate[*].signing_key_pair_id)
}

output "e2e_gate_cookie_domain" {
  description = "Domain the gate's signed cookies are scoped to, set as the E2E_GATE_COOKIE_DOMAIN environment variable. Null when the gate is off"
  value       = one(module.staging_access_gate[*].cookie_domain)
}
