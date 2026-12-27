locals {
  e2e_isolation_enabled      = contains(["staging", "production"], var.environment)
  e2e_isolation_ssm_prefix   = "/${local.prefix}/e2e/isolation"
  e2e_isolation_fixture      = jsondecode(file("${path.module}/templates/e2e_isolation.json"))
  e2e_isolation_email_domain = var.environment == "production" ? "isolation.invalid" : local.environment_domain

  e2e_isolation_tenants = {
    for name, tenant in local.e2e_isolation_fixture.tenants : name => merge(tenant, {
      email = "${tenant.email_local_part}@${local.e2e_isolation_email_domain}"
    }) if local.e2e_isolation_enabled
  }

  e2e_isolation_parameter_arns = [for parameter in aws_ssm_parameter.e2e_isolation : parameter.arn]

  e2e_isolation_statements = [for statement in [
    {
      sid       = "E2EReadIsolationCredentials"
      actions   = ["ssm:GetParameter"]
      resources = local.e2e_isolation_parameter_arns
    },
    {
      sid       = "E2EDecryptIsolationCredentials"
      actions   = ["kms:Decrypt"]
      resources = data.aws_kms_key.ssm[*].arn
      condition = {
        StringEquals = {
          "kms:ViaService"                      = ["ssm.${var.aws_region}.amazonaws.com"]
          "kms:EncryptionContext:PARAMETER_ARN" = local.e2e_isolation_parameter_arns
        }
      }
    },
    {
      sid       = "E2ESeedIsolationCredentials"
      actions   = ["dynamodb:GetItem", "dynamodb:PutItem"]
      resources = [module.identity.table_arns["credentials"]]
      condition = {
        "ForAllValues:StringEquals" = {
          "dynamodb:LeadingKeys" = [for tenant in local.e2e_isolation_tenants : tenant.user_id]
          "dynamodb:Attributes"  = ["user_id", "credential_type", "secret", "created_at", "updated_at"]
        }
      }
    },
    {
      sid       = "E2ESeedIsolationUsers"
      actions   = ["dynamodb:PutItem"]
      resources = [module.identity_users.table_arns["users"]]
      condition = {
        "ForAllValues:StringEquals" = {
          "dynamodb:LeadingKeys" = [for tenant in local.e2e_isolation_tenants : tenant.user_id]
          "dynamodb:Attributes"  = ["id", "email", "email_lower", "display_name", "email_verified", "disabled", "is_admin", "e2e_user", "created_at", "org_id"]
        }
      }
    },
    {
      sid       = "E2ESeedIsolationMonitors"
      actions   = ["dynamodb:PutItem"]
      resources = [module.dynamodb.table_arns["main"]]
      condition = {
        "ForAllValues:StringEquals" = {
          "dynamodb:LeadingKeys" = [for tenant in local.e2e_isolation_tenants : "ORG#${tenant.org_id}"]
          "dynamodb:Attributes"  = ["PK", "SK", "monitor_id", "org_id", "name", "type", "interval_s", "threshold", "state", "consecutive_failures", "paused", "version", "created_at", "updated_at", "check_json", "monitor_count"]
        }
      }
    },
  ] : statement if local.e2e_isolation_enabled]
}

data "aws_kms_key" "ssm" {
  count = local.e2e_isolation_enabled ? 1 : 0

  key_id = "alias/aws/ssm"
}

ephemeral "random_password" "e2e_isolation" {
  for_each = local.e2e_isolation_tenants

  length  = 40
  special = false
}

resource "aws_ssm_parameter" "e2e_isolation" {
  for_each = local.e2e_isolation_tenants

  name        = "${local.e2e_isolation_ssm_prefix}/${each.key}"
  description = "Sign-in of the ${each.key} ${var.environment} isolation e2e account, as JSON {email, password, user_id}. Written once from an ephemeral password, so it is never in state or a plan; read only by the e2e role at run time."
  type        = "SecureString"
  key_id      = data.aws_kms_key.ssm[0].arn
  value_wo = jsonencode({
    email    = each.value.email
    password = ephemeral.random_password.e2e_isolation[each.key].result
    user_id  = each.value.user_id
  })
  value_wo_version = 1
}

removed {
  from = aws_dynamodb_table_item.e2e_isolation_user

  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_dynamodb_table_item.e2e_isolation_monitor

  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_dynamodb_table_item.e2e_isolation_monitor_counter

  lifecycle {
    destroy = false
  }
}
