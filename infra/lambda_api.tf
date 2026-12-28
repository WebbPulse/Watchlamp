locals {
  lambda_artifact_bucket_name = module.github_actions_role.lambda_artifact_bucket_name

  api_runtime_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "MainTable"
        Effect = "Allow"
        Action = [
          "dynamodb:BatchGetItem",
          "dynamodb:BatchWriteItem",
          "dynamodb:ConditionCheckItem",
          "dynamodb:DeleteItem",
          "dynamodb:DescribeTable",
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:Query",
          "dynamodb:UpdateItem",
        ]
        Resource = concat(
          module.dynamodb.table_arns_list,
          [for arn in module.dynamodb.table_arns_list : "${arn}/index/*"],
        )
      },
      {
        Sid      = "EventBus"
        Effect   = "Allow"
        Action   = ["events:PutEvents"]
        Resource = [aws_cloudwatch_event_bus.main.arn]
      },
      merge(module.secrets.read_policy_statement, { Sid = "EnvelopeMasterKey" }),
      merge(module.linear_secrets.read_policy_statement, { Sid = "LinearClientSecret" }),
    ]
  })
}

module "api_lambda" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-api"
  version = "2.106.0"

  name = local.prefix

  code_delivery     = "ci"
  bootstrap_package = "placeholder"

  artifact = {
    s3_bucket = local.lambda_artifact_bucket_name
    s3_key    = "lambda/watchlamp-api/bootstrap.zip"
  }

  memory_size = 1024
  timeout     = 15

  web_adapter_readiness_check_path = "/ping"

  environment_variables = merge(local.status_page_api_environment, local.identity_api_environment, {
    ENVIRONMENT           = var.environment
    SERVICE_NAME          = "watchlamp-api"
    DYNAMODB_TABLE_PREFIX = local.prefix
    EVENT_BUS_NAME        = aws_cloudwatch_event_bus.main.name
    CORS_ALLOW_ORIGINS    = jsonencode(local.frontend_urls)

    ENVELOPE_MASTER_SECRET_ID = module.secrets.arns["envelope-master"]
    ALERT_QUEUE_URLS          = jsonencode(local.alert_queue_urls)

    ALERT_EMAIL_FROM              = local.alert_email_from
    ALERT_EMAIL_CONFIGURATION_SET = local.alert_email_configuration_set_name

    API_URL                 = local.api_public_url
    STANDUPLESS_ALERTS_URL  = local.standupless_alerts_url
    DASHBOARD_URL           = module.dashboard.frontend_url
    LINEAR_CLIENT_ID        = local.linear_client_id
    LINEAR_CLIENT_SECRET_ID = module.linear_secrets.arns["linear-client-secret"]
    LINEAR_REDIRECT_URI     = local.linear_redirect_uri

    CHECK_SCHEDULE_GROUP     = aws_scheduler_schedule_group.checks.name
    CHECK_SCHEDULER_ROLE_ARN = aws_iam_role.check_scheduler.arn
    CHECK_WORKER_ARN         = local.check_worker_alias_arn
  })

  api_role = {
    inline_policies = {
      api-runtime    = local.api_runtime_policy
      alert-producer = local.alert_producer_policy
    }
  }

  workers = {
    alert-worker = {
      handler     = "app.alert_worker.handler"
      timeout     = local.alert_worker_timeout_seconds
      memory_size = 512
      description = "Delivers queued incident alerts to email, webhook, Standupless and Linear sinks"
      environment_variables = {
        SERVICE_NAME           = "watchlamp-alert-worker"
        STANDUPLESS_ALERTS_URL = local.standupless_alerts_url
      }
    }
  }

  worker_role = {
    inline_policies = {
      alert-worker = local.alert_worker_policy
    }
    secret_arns = [module.secrets.arns["envelope-master"], module.linear_secrets.arns["linear-client-secret"]]
  }

  log_retention_days    = 7
  log_format            = "JSON"
  application_log_level = "INFO"
  system_log_level      = "INFO"

  tracing_mode = "Active"

  lambda_permission_statement_id = "AllowAPIGatewayInvokeLive-api"
}

resource "aws_iam_role_policy" "github_actions_api_lambda_deploy" {
  name   = "lambda-api-deploy"
  role   = module.github_actions_role.role_name
  policy = module.api_lambda.deploy_policy_json
}

resource "aws_servicequotas_service_quota" "lambda_concurrent_executions" {
  service_code = "lambda"
  quota_code   = "L-B99A9384"
  value        = 1000
}
