locals {
  status_renderer_function_name   = "${local.prefix}-status-renderer"
  status_renderer_timeout_seconds = 120

  status_renderer_function_arn = "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${local.status_renderer_function_name}"

  status_renderer_event_pattern = jsonencode({
    "detail-type" = [{ prefix = "incident." }, "check.state_changed"]
  })
}

module "status_renderer" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-function"
  version = "2.52.0"

  function_name = local.status_renderer_function_name
  description   = "Re-renders each status page's status.json on monitor and incident changes, and nightly"
  runtime       = "python3.13"
  handler       = "app.status_worker.handler"
  architectures = ["arm64"]
  memory_size   = 512
  timeout       = local.status_renderer_timeout_seconds

  code = {
    s3_bucket = local.lambda_artifact_bucket_name
    s3_key    = var.bootstrap_artifact_s3_key
  }

  environment_variables = {
    ENVIRONMENT           = var.environment
    SERVICE_NAME          = "watchlamp-status-renderer"
    DYNAMODB_TABLE_PREFIX = local.prefix
    STATUS_PAGE_BUCKET    = module.status_page.bucket_name
  }

  log_retention_days    = 7
  log_format            = "JSON"
  application_log_level = "INFO"
  system_log_level      = "INFO"
  tracing_mode          = "Active"
}

resource "aws_lambda_alias" "status_renderer" {
  name             = "live"
  function_name    = module.status_renderer.function_name
  function_version = module.status_renderer.version

  lifecycle {
    ignore_changes = [function_version]
  }
}

resource "aws_lambda_function_event_invoke_config" "status_renderer" {
  function_name                = module.status_renderer.function_name
  qualifier                    = aws_lambda_alias.status_renderer.name
  maximum_retry_attempts       = 1
  maximum_event_age_in_seconds = 300
}

resource "aws_iam_role_policy" "status_renderer" {
  name = "status-renderer"
  role = module.status_renderer.role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadMainTable"
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:Query"]
        Resource = module.dynamodb.table_arns_list
      },
      {
        Sid      = "PublishStatusJson"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${module.status_page.bucket_arn}/pages/*"]
      },
    ]
  })
}

resource "aws_cloudwatch_event_rule" "status_renderer" {
  name           = "${local.prefix}-status-renderer"
  description    = "Sends every incident and monitor state change to the status page renderer"
  event_bus_name = aws_cloudwatch_event_bus.main.name
  event_pattern  = local.status_renderer_event_pattern
}

resource "aws_cloudwatch_event_target" "status_renderer" {
  rule           = aws_cloudwatch_event_rule.status_renderer.name
  event_bus_name = aws_cloudwatch_event_bus.main.name
  target_id      = "status-renderer"
  arn            = aws_lambda_alias.status_renderer.arn
}

resource "aws_lambda_permission" "status_renderer_events" {
  statement_id  = "AllowStatusRendererRule"
  action        = "lambda:InvokeFunction"
  function_name = module.status_renderer.function_name
  qualifier     = aws_lambda_alias.status_renderer.name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.status_renderer.arn
}

resource "aws_iam_role" "status_renderer_scheduler" {
  name               = "${local.prefix}-status-renderer-scheduler"
  description        = "Assumed by EventBridge Scheduler to run the nightly status page re-render"
  assume_role_policy = data.aws_iam_policy_document.check_scheduler_assume.json
}

resource "aws_iam_role_policy" "status_renderer_scheduler_invoke" {
  name = "invoke-status-renderer"
  role = aws_iam_role.status_renderer_scheduler.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "InvokeStatusRenderer"
        Effect   = "Allow"
        Action   = ["lambda:InvokeFunction"]
        Resource = [aws_lambda_alias.status_renderer.arn]
      },
    ]
  })
}

resource "aws_scheduler_schedule" "status_renderer_nightly" {
  name        = "${local.prefix}-status-renderer-nightly"
  description = "Re-renders every status page just after UTC midnight so the daily bars roll over"

  schedule_expression          = "cron(5 0 * * ? *)"
  schedule_expression_timezone = "UTC"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_alias.status_renderer.arn
    role_arn = aws_iam_role.status_renderer_scheduler.arn
    input    = jsonencode({ action = "nightly" })

    retry_policy {
      maximum_retry_attempts = 2
    }
  }
}

resource "aws_iam_role_policy" "github_actions_status_renderer_deploy" {
  name = "status-renderer-deploy"
  role = module.github_actions_role.role_name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "PublishCode"
        Effect = "Allow"
        Action = [
          "lambda:UpdateFunctionCode",
          "lambda:PublishVersion",
          "lambda:GetFunction",
          "lambda:GetFunctionConfiguration",
          "lambda:GetAlias",
          "lambda:UpdateAlias",
        ]
        Resource = [local.status_renderer_function_arn, "${local.status_renderer_function_arn}:*"]
      },
    ]
  })
}

output "status_renderer_function_name" {
  description = "Name of the Lambda function that re-renders and publishes each status page's status.json"
  value       = module.status_renderer.function_name
}
