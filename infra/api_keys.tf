module "api_keys" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/dynamodb-tables"
  version = "2.106.0"

  name_prefix = local.prefix

  tables = {
    api-keys = {
      attributes = [
        { name = "key_hash", type = "S" },
        { name = "user_id", type = "S" },
        { name = "tenant_id", type = "S" },
        { name = "created_at", type = "S" },
      ]
      hash_key = "key_hash"
      global_secondary_indexes = [
        {
          name            = "user_id-created_at-index"
          hash_key        = "user_id"
          range_key       = "created_at"
          projection_type = "ALL"
        },
        {
          name            = "tenant_id-created_at-index"
          hash_key        = "tenant_id"
          range_key       = "created_at"
          projection_type = "ALL"
        },
      ]
    }
  }

  point_in_time_recovery = var.environment == "production"
  deletion_protection    = var.environment == "production"
}

resource "aws_iam_role_policy" "api_keys" {
  name = "api-keys"
  role = module.api_lambda.role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ManageApiKeys"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
        ]
        Resource = [module.api_keys.table_arns["api-keys"]]
      },
      {
        Sid      = "ListOrgApiKeys"
        Effect   = "Allow"
        Action   = ["dynamodb:Query"]
        Resource = ["${module.api_keys.table_arns["api-keys"]}/index/tenant_id-created_at-index"]
      },
    ]
  })
}
