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

output "identity_jwt_route_keys" {
  description = "Route keys that require a verified tenant token. Enforced at the gateway once identity_issuer is set, and by the app's claims dependency in every case."
  value       = module.api.identity_jwt_route_keys
}

output "identity_jwt_authorizer_id" {
  description = "Id of the gateway's JWT authorizer, null while identity_issuer is unset."
  value       = module.api.identity_jwt_authorizer_id
}
