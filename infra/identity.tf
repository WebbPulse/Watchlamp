locals {
  identity_issuer             = "${local.api_public_url}/api/auth"
  identity_registrable_domain = local.environment_domain
  identity_email_from         = "no-reply@${local.environment_domain}"

  identity_api_environment = merge(module.identity.identity_environment, {
    IDENTITY_ENVIRONMENT             = var.environment
    IDENTITY_PRODUCT_NAME            = "Watchlamp"
    IDENTITY_RP_NAME                 = "Watchlamp"
    IDENTITY_FRONTEND_BASE_URL       = module.dashboard.frontend_url
    IDENTITY_EMAIL_FROM              = local.identity_email_from
    IDENTITY_SES_CONFIGURATION_SET   = local.alert_email_configuration_set_name
    IDENTITY_EPHEMERAL_USERS_ENABLED = tostring(var.environment != "production")
  })
}

module "identity" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/identity"
  version = "2.106.0"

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

module "identity_users" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/dynamodb-tables"
  version = "2.106.0"

  name_prefix = local.prefix

  tables = {
    users = {
      attributes = [
        { name = "id", type = "S" },
        { name = "email_lower", type = "S" },
      ]
      hash_key = "id"
      global_secondary_indexes = [
        { name = "email_lower-index", hash_key = "email_lower" },
      ]
    }
  }

  point_in_time_recovery = true
  deletion_protection    = var.environment == "production"
}

module "rate_limits" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/dynamodb-tables"
  version = "2.106.0"

  name_prefix = local.prefix

  tables = {
    rate-limits = {
      attributes = [
        { name = "pk", type = "S" },
      ]
      hash_key      = "pk"
      ttl_attribute = "expires_at"
    }
  }

  point_in_time_recovery = false
  deletion_protection    = var.environment == "production"
}

resource "aws_iam_role_policy" "api_rate_limits" {
  name = "rate-limits"
  role = module.api_lambda.role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "RateLimits"
        Effect = "Allow"
        Action = [
          "dynamodb:DeleteItem",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
        ]
        Resource = module.rate_limits.table_arns_list
      },
    ]
  })
}

resource "aws_iam_role_policy" "api_identity_users" {
  name = "identity-users"
  role = module.api_lambda.role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "IdentityUsers"
        Effect = "Allow"
        Action = [
          "dynamodb:ConditionCheckItem",
          "dynamodb:DeleteItem",
          "dynamodb:DescribeTable",
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:Query",
          "dynamodb:UpdateItem",
        ]
        Resource = concat(
          module.identity_users.table_arns_list,
          [for arn in module.identity_users.table_arns_list : "${arn}/index/*"],
        )
      },
    ]
  })
}
