locals {
  alert_sink_types = toset(["email", "linear", "standupless", "webhook"])

  standupless_alerts_url = var.environment == "production" ? "https://api.standupless.dev/v1/alerts" : "https://api.staging.standupless.dev/v1/alerts"

  linear_client_id = "bb58e28575fe0de841b54b90c14b68c3"

  api_public_url = var.environment == "production" ? "https://api.${var.domain_name}" : "https://api.staging.${var.domain_name}"

  linear_redirect_uri = var.environment == "production" ? "https://api.${var.domain_name}/v1/integrations/linear/callback" : "https://api.staging.${var.domain_name}/v1/integrations/linear/callback"

  alert_worker_timeout_seconds = 60

  alert_queue_visibility_seconds = 6 * local.alert_worker_timeout_seconds

  alert_queue_urls = { for type, queue in module.alert_queue : type => queue.queue_url }

  alert_queue_arns = [for queue in module.alert_queue : queue.queue_arn]

  alert_producer_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "AlertQueues"
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = local.alert_queue_arns
      },
      {
        Sid      = "SendConfirmationEmail"
        Effect   = "Allow"
        Action   = ["ses:SendEmail"]
        Resource = ["arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:identity/*"]
      },
    ]
  })

  alert_worker_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "MainTable"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:Query",
          "dynamodb:UpdateItem",
        ]
        Resource = module.dynamodb.table_arns_list
      },
      {
        Sid      = "RetryLater"
        Effect   = "Allow"
        Action   = ["sqs:ChangeMessageVisibility"]
        Resource = local.alert_queue_arns
      },
      {
        Sid      = "SendAlertEmail"
        Effect   = "Allow"
        Action   = ["ses:SendEmail"]
        Resource = ["arn:aws:ses:${var.aws_region}:${data.aws_caller_identity.current.account_id}:identity/*"]
      },
    ]
  })
}

module "alert_queue" {
  source   = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/sqs-queue"
  version  = "2.65.0"
  for_each = local.alert_sink_types

  name = "${local.prefix}-alerts-${each.key}"

  visibility_timeout_seconds = local.alert_queue_visibility_seconds
  consumer_timeout_seconds   = local.alert_worker_timeout_seconds
  max_receive_count          = 8
}

resource "aws_cloudwatch_metric_alarm" "alert_dead_letters" {
  for_each = local.alert_sink_types

  alarm_name        = "${local.prefix}-alerts-${each.key}-dead-letters"
  alarm_description = "Watchlamp ${each.key} alerts exhausted their retries and are waiting in ${module.alert_queue[each.key].dead_letter_queue_name}."

  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  dimensions          = { QueueName = module.alert_queue[each.key].dead_letter_queue_name }
  statistic           = "Maximum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}

module "alert_worker_events" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/lambda-event-source"
  version = "2.65.0"

  function_name            = module.api_lambda.workers["alert-worker"].alias_arn
  function_timeout_seconds = local.alert_worker_timeout_seconds
  role_name                = module.api_lambda.worker_role_name
  policy_name_prefix       = "alert-queue"

  event_sources = {
    for type in local.alert_sink_types : type => {
      source_arn                       = module.alert_queue[type].queue_arn
      batch_size                       = 1
      maximum_concurrency              = 5
      queue_visibility_timeout_seconds = local.alert_queue_visibility_seconds
    }
  }
}

module "linear_secrets" {
  source  = "terraform.webbpulse.com/WebbPulse/platform-modules/aws//modules/app-secrets"
  version = "2.65.0"

  name_prefix = "${local.project}/${var.environment}"

  secrets = {
    linear-client-secret = {
      description             = "Client secret of the Watchlamp Linear OAuth app, for redeeming install codes and refreshing alert sink tokens. Populated out of band from 1Password; Terraform never holds the value."
      recovery_window_in_days = 30
    }
  }

  policy_actions = ["secretsmanager:GetSecretValue"]
}
