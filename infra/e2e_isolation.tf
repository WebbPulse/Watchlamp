locals {
  e2e_isolation_enabled    = var.environment == "staging"
  e2e_isolation_ssm_prefix = "/${local.prefix}/e2e/isolation"
  e2e_isolation_fixture    = jsondecode(file("${path.module}/templates/e2e_isolation.json"))

  e2e_isolation_tenants = {
    for name, tenant in local.e2e_isolation_fixture.tenants : name => merge(tenant, {
      email = "${tenant.email_local_part}@${local.environment_domain}"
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
  description = "Sign-in of the ${each.key} staging isolation e2e account, as JSON {email, password, user_id}. Written once from an ephemeral password, so it is never in state or a plan; read only by the e2e role at run time."
  type        = "SecureString"
  key_id      = data.aws_kms_key.ssm[0].arn
  value_wo = jsonencode({
    email    = each.value.email
    password = ephemeral.random_password.e2e_isolation[each.key].result
    user_id  = each.value.user_id
  })
  value_wo_version = 1
}

resource "aws_dynamodb_table_item" "e2e_isolation_user" {
  for_each = local.e2e_isolation_tenants

  table_name = module.identity_users.table_names["users"]
  hash_key   = "id"

  item = templatefile("${path.module}/templates/e2e_isolation_user.json.tftpl", {
    user_id      = each.value.user_id
    email        = each.value.email
    org_id       = each.value.org_id
    display_name = "Watchlamp isolation ${each.key}"
    created_at   = local.e2e_isolation_fixture.created_at
  })
}

resource "aws_dynamodb_table_item" "e2e_isolation_monitor" {
  for_each = local.e2e_isolation_tenants

  table_name = module.dynamodb.table_names["main"]
  hash_key   = "PK"
  range_key  = "SK"

  item = templatefile("${path.module}/templates/e2e_isolation_monitor.json.tftpl", {
    org_id     = each.value.org_id
    monitor_id = each.value.monitor_id
    name       = "Isolation probe ${each.key}"
    created_at = local.e2e_isolation_fixture.created_at
    check_json = jsonencode(local.e2e_isolation_fixture.check_json)
  })
}

resource "aws_dynamodb_table_item" "e2e_isolation_monitor_counter" {
  for_each = local.e2e_isolation_tenants

  table_name = module.dynamodb.table_names["main"]
  hash_key   = "PK"
  range_key  = "SK"

  item = templatefile("${path.module}/templates/e2e_isolation_monitor_counter.json.tftpl", {
    org_id = each.value.org_id
  })
}
